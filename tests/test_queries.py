import pytest

from umucollect.config.accounts import since_date
from umucollect.config.schema import UMUCollectProjectConfig


def config(queries, **extra):
    return UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "credentials": [
                {"id": "apify_main", "provider": "apify", "env": "APIFY_TOKEN"},
                {"id": "yt_main", "provider": "youtube", "env": "YOUTUBE_API_KEY"},
            ],
            "queries": queries,
            **extra,
        }
    )


Q29N = {"id": "q29n", "terms": ["#29N"], "category": "elections", "language": "es"}


def test_a_query_expands_to_one_search_per_platform():
    sources = {source.id: source for source in config([Q29N]).sources}

    assert list(sources) == [
        "q29n_x_search",
        "q29n_tiktok_search",
        "q29n_instagram_search",
        "q29n_youtube_search",
    ]
    assert {(source.query, source.category) for source in sources.values()} == {
        ("#29N", "elections")
    }
    assert {source.account for source in sources.values()} == {None}
    assert sources["q29n_youtube_search"].credential == "yt_main"
    assert sources["q29n_x_search"].credential == "apify_main"

    day = since_date(1)  # default since_days: 1
    x = sources["q29n_x_search"].options
    assert x["input"]["searchTerms"] == [f"#29N since:{day} lang:es"]
    assert x["input"]["sort"] == "Latest"
    assert x["input"]["maxItems"] == x["max_results"] == 20  # default posts: 20

    tiktok = sources["q29n_tiktok_search"].options["input"]
    assert tiktok["searchQueries"] == ["29N"]  # with # TikTok returns nothing
    assert tiktok["videoSearchSorting"] == "LATEST"
    assert tiktok["videoSearchDateFilter"] == "PAST_24_HOURS"
    assert tiktok["commentsPerPost"] == 0

    instagram = sources["q29n_instagram_search"].options["input"]
    assert instagram["directUrls"] == ["https://www.instagram.com/explore/tags/29n/"]
    assert instagram["onlyPostsNewerThan"] == "1 days"

    youtube = sources["q29n_youtube_search"].options
    assert youtube["queries"] == ["#29N"]
    assert youtube["order"] == "date"
    assert youtube["published_after"] == day
    assert youtube["language"] == "es"
    assert youtube["details"] is True


def test_platforms_terms_and_comments():
    sources = {
        source.id: source
        for source in config(
            [
                {
                    "id": "e",
                    "terms": ["elecciones", "29N"],
                    "platforms": ["instagram", "x"],
                    "posts": 5,
                    "comments_per_post": 10,
                    "since_days": 7,
                }
            ]
        ).sources
    }

    assert list(sources) == [
        "e_instagram_search",
        "e_instagram_comments",
        "e_x_search",
        "e_x_comments",
    ]
    # Instagram: the hashtag page of each term.
    assert sources["e_instagram_search"].options["input"]["directUrls"] == [
        "https://www.instagram.com/explore/tags/elecciones/",
        "https://www.instagram.com/explore/tags/29n/",
    ]
    assert sources["e_instagram_search"].options["max_results"] == 10
    assert sources["e_instagram_comments"].options["inputs_from"]["source"] == (
        "e_instagram_search"
    )
    assert sources["e_instagram_comments"].options["max_results"] == 100
    assert sources["e_x_comments"].options["inputs_from"]["source"] == "e_x_search"
    assert sources["e_x_comments"].options["max_results"] == 50
    assert sources["e_x_search"].options["input"]["searchTerms"] == [
        f"elecciones since:{since_date(7)}",
        f"29N since:{since_date(7)}",
    ]


def test_query_yaml_errors():
    with pytest.raises(ValueError, match="facebook"):
        config([{"id": "q", "terms": ["#29N"], "platforms": ["facebook"]}])
    with pytest.raises(ValueError):
        config([{"id": "q", "terms": []}])
    with pytest.raises(ValueError, match="repeated id q"):
        config([{"id": "q", "terms": ["a"]}, {"id": "q", "terms": ["b"]}])


def test_accounts_and_queries_together():
    sources = config(
        [{"id": "q", "terms": ["#29N"], "platforms": ["youtube"]}],
        accounts=[{"id": "a", "platforms": {"tiktok": "a"}}],
    ).sources

    assert [source.id for source in sources] == [
        "a_tiktok_profile",
        "a_tiktok_videos",
        "q_youtube_search",
    ]


def test_youtube_search_with_details_has_statistics_and_comments():
    from umucollect.normalize import normalize_payload

    payload = {
        "platform": "youtube",
        "responses": [
            {
                "query": "#29N",
                "response": {"items": [{"id": {"videoId": "v1"}, "snippet": {"title": "t"}}]},
            }
        ],
        "video_ids": ["v1"],
        "video_pages": [
            {
                "items": [
                    {
                        "id": "v1",
                        "snippet": {
                            "channelId": "UC1",
                            "channelTitle": "Canal",
                            "publishedAt": "2026-10-20T10:00:00Z",
                            "title": "Debate #29N",
                        },
                        "statistics": {"viewCount": "100", "likeCount": "0", "commentCount": "1"},
                    }
                ]
            }
        ],
        "comments": {
            "v1": {
                "thread_pages": [
                    {
                        "items": [
                            {
                                "id": "c1",
                                "snippet": {
                                    "totalReplyCount": 0,
                                    "topLevelComment": {
                                        "id": "c1",
                                        "snippet": {"textOriginal": "hola", "videoId": "v1"},
                                    },
                                },
                            }
                        ]
                    }
                ],
                "reply_pages": {},
                "error": None,
            }
        },
    }

    records = normalize_payload(payload)
    [post] = [r for r in records if r["record_type"] == "post"]
    [comment] = [r for r in records if r["record_type"] == "comment"]
    assert post["metrics"] == {"likes": 0, "comments": 1, "views": 100}  # 0 is not null
    assert post["author_handle"] == "Canal"
    assert comment["post_id"] == "v1"
