import pytest

from umucollect.connectors.youtube.channel import _collect_comments, channel_lookup
from umucollect.connectors.youtube.client import YouTubeApiError
from umucollect.media.extract import extract_media_refs


def test_channel_lookup_from_links():
    assert channel_lookup("https://www.youtube.com/user/BilbaoBBKLiveOficial", {}) == {
        "forUsername": "BilbaoBBKLiveOficial"
    }
    assert channel_lookup("https://www.youtube.com/@bilbaobbkliveoficial", {}) == {
        "forHandle": "bilbaobbkliveoficial"
    }
    assert channel_lookup("https://www.youtube.com/channel/UC123", {}) == {"id": "UC123"}
    assert channel_lookup(None, {"channel_id": "UC9"}) == {"id": "UC9"}

    with pytest.raises(ValueError):
        channel_lookup("https://www.youtube.com/c/legacy", {})


class FakeClient:
    """commentThreads: one thread with 7 replies (5 embedded), one with 1; comments.list pages."""

    def __init__(self, disabled=False):
        self.disabled = disabled
        self.calls = []

    def get(self, endpoint, params):
        self.calls.append((endpoint, params))

        if endpoint == "commentThreads":
            if self.disabled:
                raise YouTubeApiError("403 commentsDisabled")
            return {
                "items": [
                    {
                        "id": "T1",
                        "snippet": {"totalReplyCount": 7},
                        "replies": {"comments": [{"id": f"T1.{i}"} for i in range(5)]},
                    },
                    {
                        "id": "T2",
                        "snippet": {"totalReplyCount": 1},
                        "replies": {"comments": [{"id": "T2.0"}]},
                    },
                ]
            }

        if endpoint == "comments":
            if "pageToken" not in params:
                return {"items": [{"id": f"T1.{i}"} for i in range(4)], "nextPageToken": "p2"}
            return {"items": [{"id": f"T1.{i}"} for i in range(4, 7)]}

        raise AssertionError(endpoint)


def test_comments_fetch_missing_replies_with_pagination():
    client = FakeClient()

    result = _collect_comments(client, "v1", max_threads=100, include_replies=True)

    assert result["error"] is None
    assert list(result["reply_pages"]) == ["T1"]  # T2 already has all its replies embedded
    replies = [r["id"] for page in result["reply_pages"]["T1"] for r in page["items"]]
    assert replies == [f"T1.{i}" for i in range(7)]
    assert [endpoint for endpoint, _ in client.calls] == ["commentThreads", "comments", "comments"]


def test_comments_disabled_is_recorded_not_raised():
    result = _collect_comments(
        FakeClient(disabled=True), "v1", max_threads=100, include_replies=True
    )

    assert result["thread_pages"] == []
    assert "commentsDisabled" in result["error"]


def test_youtube_media_refs():
    payload = {
        "connector": "youtube/channel",
        "channel": {
            "items": [
                {
                    "id": "UC1",
                    "snippet": {
                        "thumbnails": {"default": {"url": "small"}, "high": {"url": "big"}}
                    },
                    "brandingSettings": {"image": {"bannerExternalUrl": "banner"}},
                }
            ]
        },
        "video_pages": [
            {"items": [{"id": "v1", "snippet": {"thumbnails": {"maxres": {"url": "thumb"}}}}]}
        ],
    }

    refs = {ref.media_id: ref for ref in extract_media_refs(payload)}

    assert refs["youtube:account:UC1:avatar:0"].url == "big"
    assert refs["youtube:account:UC1:banner:0"].url == "banner"
    assert refs["youtube:post:v1:thumbnail:1"].url == "thumb"
    assert refs["youtube:post:v1:video:1"].downloader == "yt-dlp"
    assert refs["youtube:post:v1:video:1"].url == "https://www.youtube.com/watch?v=v1"
