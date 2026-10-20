"""
YouTube collection by channel with the YouTube Data API v3.

For one channel it collects, keeping every API response page as returned:

1. The channel: snippet, statistics, branding (banner), topics and status.
2. The latest N uploads (from the channel's uploads playlist), or the videos listed in
   `options.video_ids`.
3. Full metadata of those videos: snippet (title, description, tags), statistics, duration,
   status, topics, live streaming and recording details.
4. All comment threads of each video and, when a thread has more replies than the API embeds,
   every reply through comments.list.

Video files, thumbnails and subtitles are downloaded later by `umucollect media` (yt-dlp).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from umucollect.config.schema import SourceConfig
from umucollect.connectors.youtube.client import YouTubeApiError, YouTubeClient
from umucollect.credentials import CredentialResolver

CHANNEL_PARTS = "snippet,statistics,brandingSettings,contentDetails,topicDetails,status"
VIDEO_PARTS = (
    "snippet,statistics,contentDetails,status,topicDetails,liveStreamingDetails,recordingDetails"
)
MAX_PAGE_SIZE = 50
MAX_COMMENTS_PAGE_SIZE = 100


def channel_lookup(link: str | None, options: dict[str, Any]) -> dict[str, str]:
    """Return the channels.list filter for a channel link or explicit options.

    Supported links: /channel/<id>, /user/<legacy name>, /@<handle>.
    """
    if options.get("channel_id"):
        return {"id": options["channel_id"]}

    if options.get("handle"):
        return {"forHandle": options["handle"].lstrip("@")}

    if not link:
        raise ValueError("A YouTube channel source needs a link, channel_id or handle")

    parts = [part for part in urlparse(link).path.split("/") if part]

    if len(parts) >= 2 and parts[0] == "channel":
        return {"id": parts[1]}

    if len(parts) >= 2 and parts[0] == "user":
        return {"forUsername": parts[1]}

    if parts and parts[0].startswith("@"):
        return {"forHandle": parts[0][1:]}

    raise ValueError(f"Unsupported YouTube channel link: {link!r}")


def _paginate(
    client: YouTubeClient,
    endpoint: str,
    params: dict[str, Any],
    *,
    max_items: int,
    page_size: int,
) -> list[dict[str, Any]]:
    """Return API response pages until max_items items or the last page."""
    pages: list[dict[str, Any]] = []
    collected = 0
    page_token = None

    while collected < max_items:
        page = client.get(
            endpoint,
            {
                **params,
                "maxResults": min(page_size, max_items - collected),
                **({"pageToken": page_token} if page_token else {}),
            },
        )
        pages.append(page)
        collected += len(page.get("items", []))
        page_token = page.get("nextPageToken")

        if not page_token:
            break

    return pages


def _collect_comments(
    client: YouTubeClient,
    video_id: str,
    *,
    max_threads: int,
    include_replies: bool,
) -> dict[str, Any]:
    """Collect comment threads of a video and, if needed, all their replies."""
    try:
        thread_pages = _paginate(
            client,
            "commentThreads",
            {
                "part": "snippet,replies",
                "videoId": video_id,
                "order": "time",
                "textFormat": "plainText",
            },
            max_items=max_threads,
            page_size=MAX_COMMENTS_PAGE_SIZE,
        )
    except YouTubeApiError as error:
        # e.g. 403 commentsDisabled: keep the reason and go on with the next video.
        return {"thread_pages": [], "reply_pages": {}, "error": str(error)[:1000]}

    reply_pages: dict[str, list[dict[str, Any]]] = {}

    if include_replies:
        for page in thread_pages:
            for thread in page.get("items", []):
                total = thread.get("snippet", {}).get("totalReplyCount", 0)
                embedded = len(thread.get("replies", {}).get("comments", []))

                # commentThreads embeds at most 5 replies; fetch the rest.
                if total > embedded:
                    reply_pages[thread["id"]] = _paginate(
                        client,
                        "comments",
                        {"part": "snippet", "parentId": thread["id"], "textFormat": "plainText"},
                        max_items=total,
                        page_size=MAX_COMMENTS_PAGE_SIZE,
                    )

    return {"thread_pages": thread_pages, "reply_pages": reply_pages, "error": None}


def run_youtube_channel_source(
    source: SourceConfig,
    resolver: CredentialResolver,
) -> dict[str, Any]:
    """Collect a YouTube channel, its latest videos and their comments."""
    if not source.credential:
        raise ValueError(f"Source {source.id!r} does not define a credential")

    credential = resolver.get(source.credential)

    if credential.provider != "youtube":
        raise ValueError(
            f"Credential {credential.id!r} is for provider "
            f"{credential.provider!r}, expected 'youtube'"
        )

    client = YouTubeClient(api_key=credential.value)

    max_videos = int(source.options.get("max_videos", 10))
    max_comments = int(source.options.get("max_comments_per_video", 1000))
    include_replies = bool(source.options.get("include_replies", True))

    channel = client.get(
        "channels", {"part": CHANNEL_PARTS, **channel_lookup(source.link, source.options)}
    )

    if not channel.get("items"):
        raise ValueError(f"YouTube channel not found for source {source.id!r}: {source.link!r}")

    uploads_id = channel["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

    upload_pages = _paginate(
        client,
        "playlistItems",
        {"part": "snippet,contentDetails,status", "playlistId": uploads_id},
        max_items=max_videos,
        page_size=MAX_PAGE_SIZE,
    )

    # Optional: only videos published on or after a date (YYYY-MM-DD or ISO), e.g. the last days.
    published_after = source.options.get("published_after")

    video_ids = [
        item["contentDetails"]["videoId"]
        for page in upload_pages
        for item in page.get("items", [])
        if not published_after
        or (item["contentDetails"].get("videoPublishedAt") or "") >= str(published_after)
    ][:max_videos]

    # Optional: specific videos of the channel instead of the latest uploads.
    if source.options.get("video_ids"):
        video_ids = [str(video_id) for video_id in source.options["video_ids"]]

    video_pages = [
        client.get(
            "videos", {"part": VIDEO_PARTS, "id": ",".join(video_ids[i : i + MAX_PAGE_SIZE])}
        )
        for i in range(0, len(video_ids), MAX_PAGE_SIZE)
    ]

    comments = {
        video_id: _collect_comments(
            client,
            video_id,
            max_threads=max_comments,
            include_replies=include_replies,
        )
        for video_id in video_ids
    }

    return {
        "connector": "youtube/channel",
        "channel": channel,
        "upload_pages": upload_pages,
        "video_ids": video_ids,
        "video_pages": video_pages,
        "comments": comments,
    }
