import json

import pytest

from umucollect.config.schema import UMUCollectProjectConfig


def config(accounts, **extra):
    return UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "credentials": [
                {"id": "apify_main", "provider": "apify", "env": "APIFY_TOKEN"},
                {"id": "yt_main", "provider": "youtube", "env": "YOUTUBE_API_KEY"},
            ],
            "accounts": accounts,
            **extra,
        }
    )


ALL_PLATFORMS = {
    "id": "umu",
    "category": "university",
    "platforms": {
        "instagram": "umu",
        "x": "@UMU",
        "tiktok": "umu",
        "facebook": "universidaddemurcia",
        "youtube": "@UniversidaddeMurcia",
    },
}


def test_an_account_expands_to_the_usual_sources():
    sources = {source.id: source for source in config([ALL_PLATFORMS]).sources}

    assert list(sources) == [
        "umu_instagram_profile",
        "umu_instagram_posts",
        "umu_instagram_comments",
        "umu_x_profile",
        "umu_x_posts",
        "umu_x_comments",
        "umu_tiktok_profile",
        "umu_tiktok_videos",
        "umu_facebook_page",
        "umu_facebook_posts",
        "umu_facebook_comments",
        "umu_youtube_channel",
    ]
    assert {(source.account, source.category) for source in sources.values()} == {
        ("umu", "university")
    }
    assert sources["umu_youtube_channel"].credential == "yt_main"
    assert sources["umu_x_posts"].credential == "apify_main"

    # Chained sources point to the posts of the same account.
    assert sources["umu_instagram_comments"].options["inputs_from"]["source"] == (
        "umu_instagram_posts"
    )
    assert sources["umu_x_comments"].options["inputs_from"]["source"] == "umu_x_posts"
    assert sources["umu_facebook_comments"].options["inputs_from"]["source"] == (
        "umu_facebook_posts"
    )

    # Handles become the links and inputs of each Actor.
    assert sources["umu_instagram_posts"].options["input"]["directUrls"] == [
        "https://www.instagram.com/umu/"
    ]
    assert sources["umu_x_posts"].options["input"]["searchTerms"] == ["from:UMU -filter:retweets"]
    assert sources["umu_youtube_channel"].options["handle"] == "@UniversidaddeMurcia"


def test_defaults_and_per_account_overrides():
    sources = {
        source.id: source
        for source in config(
            [
                {"id": "a", "platforms": {"instagram": "a", "x": "a", "tiktok": "a"}},
                {"id": "b", "platforms": {"instagram": "b"}, "posts": 2},
            ],
            account_defaults={"posts": 5, "comments_per_post": 30},
        ).sources
    }

    assert sources["a_instagram_posts"].options["input"]["resultsLimit"] == 5
    assert sources["a_instagram_comments"].options["input"]["resultsLimit"] == 30
    assert sources["a_x_posts"].options["input"]["maxItems"] == 5
    assert sources["a_x_comments"].options["input"]["maxItems"] == 150  # total, not per post
    assert sources["a_tiktok_videos"].options["input"]["resultsPerPage"] == 5
    assert sources["a_tiktok_videos"].options["input"]["commentsPerPost"] == 30
    assert sources["b_instagram_posts"].options["input"]["resultsLimit"] == 2


def test_only_the_platforms_given_and_full_urls_are_kept():
    sources = config(
        [
            {
                "id": "pp",
                "category": "party",
                "platforms": {
                    "facebook": "https://www.facebook.com/pp/",
                    "youtube": "https://www.youtube.com/channel/UC123",
                },
            }
        ]
    ).sources

    assert [source.id for source in sources] == [
        "pp_facebook_page",
        "pp_facebook_posts",
        "pp_facebook_comments",
        "pp_youtube_channel",
    ]
    assert sources[0].options["input"]["startUrls"] == [{"url": "https://www.facebook.com/pp/"}]
    assert sources[3].link == "https://www.youtube.com/channel/UC123"
    assert "handle" not in sources[3].options


def test_accounts_go_after_the_sources_of_the_yaml():
    sources = config(
        [{"id": "a", "platforms": {"tiktok": "a"}}],
        sources=[{"id": "manual", "platform": "youtube", "backend": "api"}],
    ).sources

    assert [source.id for source in sources] == ["manual", "a_tiktok_profile", "a_tiktok_videos"]
    assert sources[0].account is None


def test_validating_twice_does_not_duplicate_sources():
    first = config([ALL_PLATFORMS])
    again = UMUCollectProjectConfig.model_validate(first.model_dump(by_alias=True))

    assert [source.id for source in again.sources] == [source.id for source in first.sources]


def test_yaml_errors():
    with pytest.raises(ValueError, match="at least one platform"):
        config([{"id": "a", "platforms": {"x": ""}}])
    with pytest.raises(ValueError):
        config([{"id": "a", "platforms": {"myspace": "a"}}])
    with pytest.raises(ValueError, match="repeated id a"):
        config([{"id": "a", "platforms": {"x": "a"}}, {"id": "a", "platforms": {"x": "b"}}])
    with pytest.raises(ValueError, match="repeated id"):
        config(
            [{"id": "a", "platforms": {"tiktok": "a"}}],
            sources=[{"id": "x", "platform": "youtube"}, {"id": "x", "platform": "youtube"}],
        )


def test_several_credentials_of_a_provider_need_a_choice():
    data = {
        "project": {"id": "t"},
        "credentials": [
            {"id": "one", "provider": "apify"},
            {"id": "two", "provider": "apify"},
        ],
        "accounts": [{"id": "a", "platforms": {"x": "a"}}],
    }
    with pytest.raises(ValueError, match="several apify credentials"):
        UMUCollectProjectConfig.model_validate(data)

    data["account_defaults"] = {"credentials": {"apify": "two"}}
    sources = UMUCollectProjectConfig.model_validate(data).sources
    assert {source.credential for source in sources} == {"two"}


def test_account_and_category_reach_every_record(tmp_path):
    from umucollect.pipeline.normalize import normalize_all

    project = config(
        [{"id": "umu", "category": "university", "platforms": {"instagram": "umu"}}],
        paths={"base": str(tmp_path)},
    )
    raw = tmp_path / "raw" / "umu_instagram_posts" / "20261019T080000Z.json"
    raw.parent.mkdir(parents=True)
    raw.write_text(
        json.dumps(
            {
                "collected_at": "2026-10-19T08:00:00+00:00",
                "account": "umu",
                "category": "university",
                "runs": [
                    {
                        "actor_id": "apify/instagram-scraper",
                        "items": [
                            {
                                "id": "p1",
                                "url": "https://www.instagram.com/p/AB/",
                                "type": "Image",
                                "ownerUsername": "umu",
                                "caption": "hola",
                            }
                        ],
                    }
                ],
            }
        )
    )

    normalize_all(project)

    posts = tmp_path / "normalized/instagram/20261019T080000Z/posts.jsonl"
    [post] = [json.loads(line) for line in posts.open()]
    assert post["collection"]["account"] == "umu"
    assert post["collection"]["category"] == "university"


def test_actors_and_inputs_can_be_changed_from_the_yaml():
    sources = {
        source.id: source
        for source in config(
            [{"id": "a", "platforms": {"instagram": "a", "tiktok": "a", "youtube": "@a"}}],
            account_defaults={
                "posts": 2,
                "sources": {
                    "instagram_posts": {"actor_id": "other/instagram-actor"},
                    "tiktok_videos": {"input": {"shouldDownloadVideos": False}},
                    "youtube_channel": {"max_comments_per_video": 100},
                },
            },
        ).sources
    }

    assert sources["a_instagram_posts"].options["actor_id"] == "other/instagram-actor"
    assert sources["a_instagram_posts"].options["input"]["resultsLimit"] == 2  # rest kept
    assert sources["a_instagram_profile"].options["actor_id"] == "apify/instagram-scraper"
    tiktok = sources["a_tiktok_videos"].options["input"]
    assert tiktok["shouldDownloadVideos"] is False
    assert tiktok["resultsPerPage"] == 2
    assert sources["a_youtube_channel"].options["max_comments_per_video"] == 100

    with pytest.raises(ValueError, match="unknown 'instagram_reels'"):
        config(
            [{"id": "a", "platforms": {"x": "a"}}],
            account_defaults={"sources": {"instagram_reels": {}}},
        )


def test_comment_sources_have_a_total_limit_enforced_by_apify():
    sources = {
        source.id: source
        for source in config(
            [{"id": "a", "platforms": {"instagram": "a", "x": "a", "facebook": "a"}}],
            account_defaults={"posts": 5, "comments_per_post": 50},
        ).sources
    }

    # Replies are separate results the Actors do not limit: room for as many as comments.
    assert sources["a_instagram_comments"].options["max_results"] == 250  # no replies
    assert sources["a_facebook_comments"].options["max_results"] == 500
    assert sources["a_x_comments"].options["max_results"] == 250
    assert "max_results" not in sources["a_instagram_posts"].options

    no_replies = config(
        [{"id": "b", "platforms": {"instagram": "b"}, "replies": False}],
        account_defaults={"posts": 5, "comments_per_post": 50},
    ).sources
    assert no_replies[2].options["max_results"] == 250
    facebook = config(
        [{"id": "c", "platforms": {"facebook": "c"}, "replies": False}],
        account_defaults={"posts": 5, "comments_per_post": 50},
    ).sources
    assert facebook[2].options["max_results"] == 250


def test_since_days_adds_the_date_filter_of_each_actor():
    from umucollect.config.accounts import since_date

    sources = {
        source.id: source
        for source in config([ALL_PLATFORMS], account_defaults={"since_days": 3}).sources
    }
    day = since_date(3)

    assert sources["umu_instagram_posts"].options["input"]["onlyPostsNewerThan"] == "3 days"
    assert sources["umu_facebook_posts"].options["input"]["onlyPostsNewerThan"] == "3 days"
    assert sources["umu_x_posts"].options["input"]["searchTerms"] == [
        f"from:UMU -filter:retweets since:{day}"
    ]
    assert sources["umu_tiktok_videos"].options["input"]["oldestPostDateUnified"] == "3 days"
    assert sources["umu_youtube_channel"].options["published_after"] == day
    # Profiles and comments are not filtered by date.
    assert "onlyPostsNewerThan" not in sources["umu_instagram_profile"].options["input"]

    without = {source.id: source for source in config([ALL_PLATFORMS]).sources}
    assert "onlyPostsNewerThan" not in without["umu_instagram_posts"].options["input"]
    assert "published_after" not in without["umu_youtube_channel"].options


def test_x_and_tiktok_profiles_ignore_the_date_window():
    """The profile (followers) is updated every day, even without new posts in the window."""
    sources = {
        source.id: source
        for source in config([ALL_PLATFORMS], account_defaults={"since_days": 7}).sources
    }

    x_profile = sources["umu_x_profile"].options["input"]
    assert x_profile["searchTerms"] == ["from:UMU -filter:retweets"]
    assert x_profile["maxItems"] == 1
    tiktok_profile = sources["umu_tiktok_profile"].options["input"]
    assert tiktok_profile["resultsPerPage"] == 1
    assert tiktok_profile["commentsPerPost"] == 0
    assert "oldestPostDateUnified" not in tiktok_profile
    assert "shouldDownloadVideos" not in tiktok_profile


def test_instagram_replies_source_is_optional():
    without = [source.id for source in config([ALL_PLATFORMS]).sources]
    assert "umu_instagram_replies" not in without  # off by default: no extra cost

    sources = {
        source.id: source
        for source in config(
            [ALL_PLATFORMS],
            account_defaults={"posts": 5, "replies_per_post": 10, "replies_since_days": 2},
        ).sources
    }
    replies = sources["umu_instagram_replies"].options
    assert replies["actor_id"] == "apify/instagram-comment-scraper"
    assert replies["input"] == {"resultsLimit": 10, "includeNestedComments": True}
    assert replies["max_results"] == 100  # 5 posts x 10 x 2 (room for replies)
    assert replies["inputs_from"] == {
        "source": "umu_instagram_posts",
        "field": "url",
        "input_key": "directUrls",
        "since_days": 2,
    }


def test_chained_input_keeps_only_recent_items():
    from datetime import UTC, datetime, timedelta

    from umucollect.config.schema import SourceConfig
    from umucollect.pipeline.collect import resolve_chained_source

    now = datetime.now(UTC)
    origin = {
        "items": [
            {"url": "new", "timestamp": (now - timedelta(hours=5)).isoformat()},
            {"url": "old", "timestamp": (now - timedelta(days=5)).isoformat()},
            {"url": "no-date"},
        ]
    }
    source = SourceConfig.model_validate(
        {
            "id": "r",
            "platform": "instagram",
            "options": {
                "inputs_from": {
                    "source": "posts",
                    "field": "url",
                    "input_key": "directUrls",
                    "since_days": 2,
                }
            },
        }
    )
    effective = resolve_chained_source(source, {"posts": origin})
    assert effective.options["input"]["directUrls"] == ["new"]


def test_disabled_platforms_generate_no_sources():
    sources = [
        source.id
        for source in config(
            [ALL_PLATFORMS], account_defaults={"disabled_platforms": ["instagram"]}
        ).sources
    ]
    assert not [source for source in sources if "_instagram_" in source]
    assert "umu_x_posts" in sources and "umu_youtube_channel" in sources

    with pytest.raises(ValueError):
        config([ALL_PLATFORMS], account_defaults={"disabled_platforms": ["myspace"]})
