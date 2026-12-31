import json

import pytest

from umucollect.normalize import UnsupportedPayload, normalize_payload
from umucollect.normalize.common import iso_duration_seconds, to_count, to_utc
from umucollect.pipeline.normalize import _deduplicate
from umucollect.store import SQLiteStore

# --- Rules ------------------------------------------------------------------------------


def test_counts_keep_zero_and_hide_unknown():
    assert to_count(0) == 0
    assert to_count("0") == 0  # YouTube counters come as text
    assert to_count("1750") == 1750
    assert to_count("1,750") == 1750
    assert to_count(None) is None
    assert to_count(-1) is None  # hidden counter
    assert to_count("n/a") is None
    assert to_count(True) is None


def test_dates_to_utc():
    assert to_utc("2026-09-29T08:20:27.000Z") == "2026-09-29T08:20:27+00:00"
    assert to_utc("Sun Jul 12 19:08:03 +0000 2026") == "2026-07-12T19:08:03+00:00"
    assert to_utc(1562338162) == "2019-07-05T14:49:22+00:00"
    assert to_utc(1562338162000) == "2019-07-05T14:49:22+00:00"
    assert to_utc("June 5, 2009") == "2009-06-05"
    assert to_utc("whenever") is None
    assert to_utc(None) is None


def test_iso_duration():
    assert iso_duration_seconds("PT50S") == 50
    assert iso_duration_seconds("PT1H24M6S") == 5046
    assert iso_duration_seconds("nope") is None


# --- Platforms ----------------------------------------------------------------------------


def by_type(records, record_type):
    return [record for record in records if record["record_type"] == record_type]


def test_instagram_post_and_comment_scraper():
    posts = normalize_payload(
        {
            "runs": [
                {
                    "actor_id": "apify/instagram-scraper",
                    "items": [
                        {
                            "id": "1",
                            "url": "https://www.instagram.com/p/AB/",
                            "type": "Video",
                            "productType": "clips",
                            "timestamp": "2026-09-29T08:20:27.000Z",
                            "caption": "hola #BBL26",
                            "likesCount": 0,
                            "commentsCount": 3,
                            "hashtags": ["BBL26"],
                            "paidPartnership": False,
                            "newField": "x",
                            "latestComments": [{"id": "c1", "text": "a", "likesCount": 6}],
                        }
                    ],
                }
            ]
        }
    )
    [post] = by_type(posts, "post")
    assert post["post_type"] == "reel"
    assert post["metrics"]["likes"] == 0  # real zero kept
    assert post["metrics"]["views"] is None  # not given
    assert post["extra"] == {"newField": "x"}  # unmapped keys are kept in extra
    assert by_type(posts, "comment")[0]["post_id"] == "1"

    comments = normalize_payload(
        {
            "actor_id": "apify/instagram-comment-scraper",
            "items": [
                {
                    "id": "r1",
                    "postUrl": "https://www.instagram.com/p/AB/",
                    "parentCommentUrl": "https://www.instagram.com/p/AB/c/c1/",
                    "likesCount": 2,
                    "owner": {"id": "9", "username": "someone"},
                }
            ],
        }
    )
    [reply] = comments
    assert reply["parent_comment_id"] == "c1"
    assert reply["post_url"] == "https://www.instagram.com/p/AB/"
    assert reply["author_id"] == "9"


def test_x_tweet_is_post_and_reply_is_comment():
    records = normalize_payload(
        {
            "actor_id": "apidojo/tweet-scraper",
            "items": [
                {
                    "id": "1",
                    "createdAt": "Thu Jul 09 08:40:47 +0000 2026",
                    "fullText": "hola",
                    "likeCount": 0,
                    "isReply": False,
                    "conversationId": "1",
                    "author": {"id": "26", "userName": "bilbaobbklive", "followers": 50312},
                },
                {
                    "id": "2",
                    "isReply": True,
                    "conversationId": "1",
                    "inReplyToId": "1",
                    "likeCount": 0,
                    "author": {"id": "77", "userName": "fan"},
                },
                {"noResults": True},
            ],
        }
    )

    [post] = by_type(records, "post")
    [account] = by_type(records, "account")
    [comment] = by_type(records, "comment")
    assert post["created_at"] == "2026-07-09T08:40:47+00:00"
    assert post["metrics"]["likes"] == 0
    assert account["handle"] == "bilbaobbklive"  # only the author of posts, not of replies
    assert comment["post_id"] == "1" and comment["parent_comment_id"] is None
    assert comment["likes"] == 0


def test_tiktok_video_and_linked_comments():
    records = normalize_payload(
        {
            "actor_id": "clockworks/tiktok-scraper",
            "items": [
                {
                    "id": "v1",
                    "createTimeISO": "2026-07-12T00:28:54.000Z",
                    "isSlideshow": True,
                    "diggCount": 87,
                    "collectCount": 0,
                    "authorMeta": {"id": "a1", "name": "bilbaobbklive", "heart": 185500},
                }
            ],
            "linked_datasets": {
                "commentsDatasetUrl": {
                    "url": {
                        "items": [
                            {
                                "cid": "c1",
                                "videoWebUrl": "https://www.tiktok.com/@bilbaobbklive/video/v1",
                                "diggCount": 0,
                                "repliesToId": None,
                            }
                        ]
                    }
                }
            },
        }
    )

    [post] = by_type(records, "post")
    [account] = by_type(records, "account")
    [comment] = by_type(records, "comment")
    assert post["post_type"] == "carousel"
    assert post["metrics"]["saves"] == 0
    assert account["total_likes"] == 185500
    assert comment["post_id"] == "v1" and comment["likes"] == 0


def test_facebook_reactions_missing_types_are_zero_and_page_likes_null():
    [post] = normalize_payload(
        {
            "actor_id": "apify/facebook-posts-scraper",
            "items": [
                {
                    "postId": "f1",
                    "url": "https://www.facebook.com/reel/1/",
                    "reactionLikeCount": 8,
                    "reactionLoveCount": 1,
                    "textReferences": [{"url": "https://www.facebook.com/hashtag/bbl26?__eep__=6"}],
                    "media": [{"__typename": "Video", "playable_duration_in_ms": 32251}],
                }
            ],
        }
    )
    assert post["metrics"]["reactions"]["like"] == 8
    assert post["metrics"]["reactions"]["angry"] == 0  # absent in Facebook = 0
    assert post["metrics"]["comments"] is None  # the Actor does not give it
    assert post["hashtags"] == ["bbl26"]
    assert post["post_type"] == "reel"
    assert post["duration_s"] == pytest.approx(32.251)

    [page] = normalize_payload(
        {
            "actor_id": "apify/facebook-pages-scraper",
            "items": [
                {
                    "pageId": "100",
                    "likes": 0,
                    "info": ["Bilbao BBK Live. 173,321 followers", "32 talking about this. Página"],
                    "creation_date": "June 5, 2009",
                }
            ],
        }
    )
    assert page["total_likes"] is None  # fake 0 -> null
    assert page["talking_about"] == 32
    assert page["created_at"] == "2009-06-05"


def test_youtube_channel_counters_as_numbers_and_replies_deduplicated():
    # comments.list replies come without videoId
    reply = {"id": "t1.r1", "snippet": {"parentId": "t1", "likeCount": 0}}
    records = normalize_payload(
        {
            "connector": "youtube/channel",
            "channel": {
                "items": [
                    {
                        "id": "UC1",
                        "snippet": {"customUrl": "@bbk"},
                        "statistics": {"subscriberCount": "1750", "viewCount": "0"},
                    }
                ]
            },
            "video_pages": [
                {
                    "items": [
                        {
                            "id": "v1",
                            "snippet": {"publishedAt": "2026-03-31T10:30:47Z"},
                            "statistics": {"likeCount": "5", "commentCount": "0"},
                            "contentDetails": {"duration": "PT50S"},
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
                                    "id": "t1",
                                    "snippet": {
                                        "totalReplyCount": 6,
                                        "topLevelComment": {
                                            "id": "t1",
                                            "snippet": {"videoId": "v1"},
                                        },
                                    },
                                    "replies": {"comments": [reply]},
                                }
                            ]
                        }
                    ],
                    "reply_pages": {"t1": [{"items": [reply]}]},
                    "error": None,
                }
            },
        }
    )

    [account] = by_type(records, "account")
    assert account["followers"] == 1750 and account["total_views"] == 0

    [post] = by_type(records, "post")
    assert post["metrics"] == {"likes": 5, "comments": 0, "views": None}
    assert post["duration_s"] == 50

    comments = by_type(_deduplicate(records), "comment")
    assert sorted(c["comment_id"] for c in comments) == ["t1", "t1.r1"]  # reply only once
    assert all(c["post_id"] == "v1" for c in comments)


def test_unknown_actor_is_reported():
    with pytest.raises(UnsupportedPayload):
        normalize_payload({"actor_id": "someone/else", "items": []})


def test_depth_from_parents():
    from umucollect.normalize.thread import set_thread

    comments = [
        {"platform": "x", "comment_id": "a", "parent_comment_id": None, "depth": None},
        {"platform": "x", "comment_id": "b", "parent_comment_id": "a", "depth": None},
        {"platform": "x", "comment_id": "c", "parent_comment_id": "b", "depth": None},
        {"platform": "x", "comment_id": "d", "parent_comment_id": "missing", "depth": None},
    ]
    set_thread(comments, [])
    assert [c["depth"] for c in comments] == [0, 1, 2, 1]
    assert [c["root_comment_id"] for c in comments] == ["a", "a", "a", None]
    assert [c["parent_missing"] for c in comments] == [False, False, False, True]


# --- Store --------------------------------------------------------------------------------


def make_post(run_id, collected_at, likes):
    return {
        "id": "instagram:post:1",
        "record_type": "post",
        "platform": "instagram",
        "post_id": "1",
        "url": "https://www.instagram.com/p/AB/",
        "metrics": {"likes": likes},
        "collection": {"run_id": run_id, "source_id": "s", "collected_at": collected_at},
    }


def test_store_history_and_linking(tmp_path):
    store = SQLiteStore(tmp_path / "db.sqlite")
    store.init()

    assert store.upsert(make_post("R1", "2026-10-05T10:00:00+00:00", 10)) == "inserted"
    assert store.upsert(make_post("R2", "2026-10-05T11:00:00+00:00", 12)) == "updated"
    # Same run again (e.g. after fixing the normalizer): data refreshed, not counted twice.
    assert store.upsert(make_post("R2", "2026-10-05T11:00:00+00:00", 12)) == "refreshed"

    store.upsert(
        {
            "id": "instagram:comment:c1",
            "record_type": "comment",
            "platform": "instagram",
            "comment_id": "c1",
            "post_id": None,
            "post_url": "https://www.instagram.com/p/AB",
            "collection": {
                "run_id": "R2",
                "source_id": "c",
                "collected_at": "2026-10-05T11:00:00+00:00",
            },
        }
    )
    assert store.link_comments_to_posts() == 1

    with store.connect() as connection:
        post = connection.execute("SELECT likes, seen_count FROM posts").fetchone()
        history = connection.execute(
            "SELECT run_id, metrics_json FROM snapshots WHERE record_type = 'post' ORDER BY run_id"
        ).fetchall()
        comment = connection.execute("SELECT post_id, data_json FROM comments").fetchone()

    assert (post["likes"], post["seen_count"]) == (12, 2)
    assert [(row["run_id"], json.loads(row["metrics_json"])["likes"]) for row in history] == [
        ("R1", 10),
        ("R2", 12),
    ]
    assert comment["post_id"] == "1"
    assert json.loads(comment["data_json"])["post_id"] == "1"


def test_youtube_keyword_search_payload():
    """Raw payload of a YouTube keyword search source (connectors/youtube/search.py)."""
    records = normalize_payload(
        {
            "platform": "youtube",
            "backend": "api",
            "responses": [
                {
                    "query": "bilbao bbk live",
                    "response": {
                        "items": [
                            {
                                "id": {"kind": "youtube#video", "videoId": "v1"},
                                "snippet": {
                                    "publishedAt": "2026-07-12T10:00:00Z",
                                    "channelId": "UC1",
                                    "channelTitle": "Some channel",
                                    "title": "BBK Live 2026",
                                    "description": "Concert",
                                    "liveBroadcastContent": "none",
                                },
                            },
                            {"id": {"kind": "youtube#channel", "channelId": "UC2"}},
                        ]
                    },
                }
            ],
        }
    )

    [post] = records  # channel results are skipped
    assert post["post_id"] == "v1"
    assert post["title"] == "BBK Live 2026"
    assert post["created_at"] == "2026-07-12T10:00:00+00:00"
    assert post["extra"] == {"search_query": "bilbao bbk live"}


def test_instagram_scraper_comments_results_type():
    """apify/instagram-scraper with resultsType comments: one comment per item, newest first."""
    from umucollect.normalize.instagram import normalize_scraper_item

    [record] = normalize_scraper_item(
        {
            "id": "c1",
            "postUrl": "https://www.instagram.com/p/AB/",
            "commentUrl": "https://www.instagram.com/p/AB/c/c1",
            "text": "genial",
            "timestamp": "2026-10-20T07:50:06.000Z",
            "ownerUsername": "fan",
            "likesCount": 0,
            "repliesCount": 0,
            "replies": [],
        }
    )

    assert record["record_type"] == "comment"
    assert record["comment_id"] == "c1"
    assert record["post_url"] == "https://www.instagram.com/p/AB/"
    assert record["likes"] == 0


def test_tiktok_comment_mentions_are_real_accounts_and_emotes_apart():
    """TikTok emoticons ("[Conmovedor]") come in the Actor's mentions too; they must not be
    stored as mentions, but in `emotes` (real comments from LOS40, 2026-10-20)."""
    from umucollect.normalize.tiktok import normalize_comment

    item = {
        "cid": "c1",
        "videoWebUrl": "https://www.tiktok.com/@los40spain/video/1",
        "uid": "u1",
        "uniqueId": "fan",
        "text": "Fui el sábado [Conmovedor][Conmovedor] @AITANA @lola indigo @AITANA [Corazón rojo]",
        "mentions": ["[Conmovedor][", "[Conmovedor]", "@AITANA", "@lola indigo", "@AITANA"],
        "detailedMentions": [
            {"userId": "", "nickName": "Conmovedor][", "profileUrl": "https://www.tiktok.com/@"},
            {"userId": "", "nickName": "Conmovedor]", "profileUrl": "https://www.tiktok.com/@"},
            {"userId": "14211846", "nickName": "AITANA"},
            {"userId": "6775778572906939397", "nickName": "lola indigo"},
            {"userId": "14211846", "nickName": "AITANA"},
        ],
    }

    [comment] = normalize_comment(item)

    assert comment["mentions"] == ["AITANA", "lola indigo"]  # real ones, once each, no "@"
    assert comment["emotes"] == ["Conmovedor", "Conmovedor", "Corazón rojo"]  # with repeats
    assert comment["text_raw"] == item["text"]  # the text is never changed
    assert comment["extra"]["detailedMentions"] == item["detailedMentions"]  # ids kept


def test_tiktok_mentions_without_detailed_mentions_and_in_videos():
    from umucollect.normalize.tiktok import tiktok_mentions

    # Older raw data: only the strings; "[...]" are emoticons, not accounts.
    assert tiktok_mentions({"mentions": ["[Inocente][", "@pedri29", "[Inocente]"]}) == ["pedri29"]
    # Videos give the username (`name`), better than the display name.
    video = {
        "detailedMentions": [
            {"id": "6816418982096012294", "name": "garaduran", "nickName": "Gara Durán"}
        ]
    }
    assert tiktok_mentions(video) == ["garaduran"]
    assert tiktok_mentions({}) == []


def test_clean_mentions():
    from umucollect.normalize.common import clean_mentions

    assert clean_mentions(["@aitana", "martingarrix", "aitana", " @x ", "[Conmovedor]", ""]) == [
        "aitana",
        "martingarrix",
        "x",
    ]
    assert clean_mentions(None) is None  # not given by the platform: unknown, not empty
    assert clean_mentions([]) == []


def test_comment_mentions_from_the_text_on_instagram_and_youtube():
    from umucollect.normalize.instagram import normalize_comment_scraper_item
    from umucollect.normalize.youtube import _comment

    [instagram] = normalize_comment_scraper_item(
        {
            "id": "c1",
            "postUrl": "https://www.instagram.com/p/AB/",
            "text": "@lolaindigo es mi reina y @pabloalboran mi rey, mail a@b.com @lolaindigo",
        }
    )
    assert instagram["mentions"] == ["lolaindigo", "pabloalboran"]

    youtube = _comment(
        {"id": "r1", "snippet": {"textOriginal": "@fan_1 totalmente de acuerdo"}},
        video_id="v1",
        parent_id="t1",
        replies=None,
    )
    assert youtube["mentions"] == ["fan_1"]


def x_replies_payload():
    """Raw of an X replies source: replies to the requested conversation, a reply to a reply,
    and a promoted tweet (an ad from another account, not a reply), as in LOS40 (2026-10-21)."""

    def tweet(tweet_id, user, text, **fields):
        return {
            "type": "tweet",
            "id": tweet_id,
            "url": f"https://x.com/{user}/status/{tweet_id}",
            "text": text,
            "createdAt": "Tue Oct 21 18:00:00 +0000 2026",
            "author": {"id": f"id_{user}", "userName": user, "name": user, "followers": 10},
            "likeCount": 1,
            "replyCount": 0,
            **fields,
        }

    return {
        "actor_id": "apidojo/tweet-scraper",
        "input": {"conversationIds": ["100"], "maxItems": 50, "sort": "Latest"},
        "items": [
            tweet(
                "101",
                "fan1",
                "¡Qué ganas!",
                isReply=True,
                conversationId="100",
                inReplyToId="100",
                inReplyToUsername="Los40",
            ),
            tweet(
                "102",
                "fan2",
                "@fan1 yo también",
                isReply=True,
                conversationId="100",
                inReplyToId="101",
                inReplyToUsername="fan1",
            ),
            tweet("900", "XBusiness", "Launch ads in minutes", isReply=False, conversationId="900"),
        ],
    }


def test_x_replies_drop_promoted_tweets():
    from umucollect.media import extract_media_refs
    from umucollect.normalize.thread import set_thread

    payload = x_replies_payload()
    payload["items"][2]["extendedEntities"] = {
        "media": [{"type": "photo", "media_url_https": "https://pbs.twimg.com/media/ad.jpg"}]
    }
    records = normalize_payload(payload)

    # The ad gives no post, no account and no comment; the two replies stay.
    assert [r["record_type"] for r in records] == ["comment", "comment"]
    assert not any("XBusiness" in str(r.get("author_handle")) for r in records)
    assert not any("ad.jpg" in ref.source_url for ref in extract_media_refs(payload))

    comments = {r["comment_id"]: r for r in records}
    set_thread(list(comments.values()), [])
    assert comments["101"]["depth"] == 0 and comments["101"]["reply_to_handle"] == "Los40"
    assert comments["102"]["parent_comment_id"] == "101"
    assert comments["102"]["depth"] == 1
    assert comments["102"]["root_comment_id"] == "101"
    assert comments["102"]["reply_to_handle"] == "fan1"


def test_x_sources_without_conversations_are_not_filtered():
    payload = x_replies_payload()
    del payload["input"]  # e.g. the posts of the account (searchTerms "from:Los40")
    kinds = sorted(r["record_type"] for r in normalize_payload(payload))
    assert kinds.count("post") == 1  # the original tweet is a post there


def test_collaborators_of_instagram_and_facebook_posts():
    from umucollect.normalize.facebook import normalize_post as facebook_post
    from umucollect.normalize.instagram import normalize_post as instagram_post

    [ig] = instagram_post(
        {
            "id": "1",
            "url": "https://www.instagram.com/p/AB/",
            "ownerUsername": "los40spain",
            "coauthorProducers": [{"username": "los40usa"}, {"username": "@Teatroeslava"}],
        }
    )
    assert ig["collaborators"] == ["los40usa", "Teatroeslava"]
    [no_field] = instagram_post({"id": "2", "ownerUsername": "x"})
    assert no_field["collaborators"] is None  # not given: unknown, not empty

    [fb] = facebook_post(
        {
            "postId": "9",
            "pageName": "carac",
            "collaborators": [
                {"url": "https://www.facebook.com/carac", "short_name": "Carac"},  # itself
                {"url": "https://www.facebook.com/los40", "short_name": "LOS40 España"},
                {"url": "https://www.facebook.com/profile.php?id=1", "short_name": "Ana"},
            ],
        }
    )
    assert fb["collaborators"] == ["los40", "Ana"]  # the page name, like author_handle


def test_normalize_all_sources_includes_raw_folders_not_in_the_yaml(tmp_path):
    """A disabled platform (or a renamed source) keeps its raw data: --all-sources renormalizes it."""
    import json as _json

    from umucollect.config.schema import UMUCollectProjectConfig
    from umucollect.pipeline.normalize import normalize_all

    config = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "paths": {"base": str(tmp_path)},
            "credentials": [{"id": "a", "provider": "apify"}],
            "account_defaults": {"disabled_platforms": ["instagram"]},
            "accounts": [{"id": "bbk", "platforms": {"instagram": "bbk", "x": "bbk"}}],
        }
    )
    raw = tmp_path / "raw" / "bbk_instagram_posts" / "20261023T080000Z.json"
    raw.parent.mkdir(parents=True)
    raw.write_text(
        _json.dumps(
            {
                "platform": "instagram",
                "account": "bbk",
                "collected_at": "2026-10-23T08:00:00+00:00",
                "runs": [
                    {
                        "actor_id": "apify/instagram-scraper",
                        "items": [
                            {
                                "id": "p1",
                                "url": "https://www.instagram.com/p/AB/",
                                "ownerUsername": "bbk",
                                "coauthorProducers": [{"username": "x"}],
                            }
                        ],
                    }
                ],
            }
        )
    )

    assert normalize_all(config, run_id="20261023T080000Z") == {}  # not in the YAML
    result = normalize_all(config, run_id="20261023T080000Z", all_sources=True)
    assert result["instagram/20261023T080000Z"]["post"] == 1
    posts = tmp_path / "normalized/instagram/20261023T080000Z/posts.jsonl"
    [post] = [_json.loads(line) for line in posts.open()]
    assert post["collaborators"] == ["x"]
    assert post["collection"]["account"] == "bbk"
