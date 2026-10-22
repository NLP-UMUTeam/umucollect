"""YouTube: channel payload from connectors/youtube/channel.py and search payload (search.py)."""

from __future__ import annotations

from typing import Any

from umucollect.normalize.common import (
    Picker,
    account_record,
    clean_mentions,
    comment_record,
    hashtags_in,
    iso_duration_seconds,
    mentions_in,
    post_record,
    to_count,
    to_utc,
)

PLATFORM = "youtube"


def normalize_channel(channel: dict[str, Any]) -> dict[str, Any]:
    p = Picker(channel)
    snippet = p.get("snippet") or {}
    statistics = p.get("statistics") or {}
    topics = (p.get("topicDetails") or {}).get("topicCategories")

    # Channels can hide their subscriber count: hidden -> null, not 0.
    hidden = statistics.get("hiddenSubscriberCount") is True
    channel_id = p.get("id")

    return account_record(
        PLATFORM,
        account_id=channel_id,
        url=f"https://www.youtube.com/channel/{channel_id}" if channel_id else None,
        handle=snippet.get("customUrl"),
        display_name=snippet.get("title"),
        bio=snippet.get("description"),
        followers=None if hidden else to_count(statistics.get("subscriberCount")),
        posts_count=to_count(statistics.get("videoCount")),
        total_views=to_count(statistics.get("viewCount")),
        created_at=to_utc(snippet.get("publishedAt")),
        category=topics,
        location=snippet.get("country"),
        extra=p.extra(),
        raw=channel,
    )


def normalize_video(
    video: dict[str, Any],
    *,
    channel_handle: str | None = None,
    comments_error: str | None = None,
) -> dict[str, Any]:
    p = Picker(video)
    snippet = p.get("snippet") or {}
    statistics = p.get("statistics") or {}
    details = p.get("contentDetails") or {}
    recording = p.get("recordingDetails") or None
    live = snippet.get("liveBroadcastContent")
    video_id = p.get("id")
    text = snippet.get("description")

    comments_disabled = None
    if comments_error is not None:
        comments_disabled = "commentsDisabled" in comments_error

    post = post_record(
        PLATFORM,
        post_id=video_id,
        url=f"https://www.youtube.com/watch?v={video_id}",
        author_id=snippet.get("channelId"),
        author_handle=channel_handle,
        created_at=to_utc(snippet.get("publishedAt")),
        title=snippet.get("title"),
        text_raw=text,
        lang=snippet.get("defaultLanguage") or snippet.get("defaultAudioLanguage"),
        post_type="live"
        if live in {"live", "upcoming"} or p.get("liveStreamingDetails")
        else "video",
        hashtags=snippet.get("tags") if snippet.get("tags") is not None else hashtags_in(text),
        mentions=clean_mentions(mentions_in(text)),
        location=recording,
        duration_s=iso_duration_seconds(details.get("duration")),
        comments_disabled=comments_disabled,
        metrics={
            "likes": to_count(statistics.get("likeCount")),
            "comments": to_count(statistics.get("commentCount")),
            "views": to_count(statistics.get("viewCount")),
        },
        raw=video,
    )
    post["extra"] = p.extra()
    return post


def _comment(
    snippet_owner: dict[str, Any],
    *,
    video_id: str,
    parent_id: str | None,
    replies: int | None,
) -> dict[str, Any]:
    p = Picker(snippet_owner)
    snippet = p.get("snippet") or {}
    published = to_utc(snippet.get("publishedAt"))
    updated = to_utc(snippet.get("updatedAt"))

    comment = comment_record(
        PLATFORM,
        comment_id=p.get("id"),
        # comments.list (replies fetched apart) does not include videoId.
        post_id=snippet.get("videoId") or video_id,
        parent_comment_id=parent_id or snippet.get("parentId"),
        author_id=(snippet.get("authorChannelId") or {}).get("value"),
        author_handle=snippet.get("authorDisplayName"),
        created_at=published,
        edited_at=updated if updated and updated != published else None,
        text_raw=snippet.get("textOriginal"),
        likes=to_count(snippet.get("likeCount")),
        replies_count=replies,
        # Replies start with "@handle" of the person they answer.
        mentions=clean_mentions(mentions_in(snippet.get("textOriginal"))),
        raw=snippet_owner,
    )
    comment["extra"] = p.extra()
    return comment


def normalize_channel_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    channel_handle = None

    for channel in (payload.get("channel") or {}).get("items") or []:
        account = normalize_channel(channel)
        channel_handle = account["handle"]
        records.append(account)

    comments_by_video = payload.get("comments") or {}

    for page in payload.get("video_pages") or []:
        for video in page.get("items") or []:
            error = (comments_by_video.get(video.get("id")) or {}).get("error")
            records.append(
                normalize_video(video, channel_handle=channel_handle, comments_error=error)
            )

    for video_id, data in comments_by_video.items():
        for page in data.get("thread_pages") or []:
            for thread in page.get("items") or []:
                top = (thread.get("snippet") or {}).get("topLevelComment") or {}
                records.append(
                    _comment(
                        top,
                        video_id=video_id,
                        parent_id=None,
                        replies=to_count((thread.get("snippet") or {}).get("totalReplyCount")),
                    )
                )

                # Up to 5 replies embedded in the thread; duplicates with comments.list are
                # removed later by id.
                for reply in (thread.get("replies") or {}).get("comments") or []:
                    records.append(
                        _comment(reply, video_id=video_id, parent_id=thread.get("id"), replies=None)
                    )

        for parent_id, pages in (data.get("reply_pages") or {}).items():
            for page in pages:
                for reply in page.get("items") or []:
                    records.append(
                        _comment(reply, video_id=video_id, parent_id=parent_id, replies=None)
                    )

    return records


def normalize_search_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Keyword search results (search.list). With `details`, the videos found (videos.list:
    statistics) and their comments, as in a channel; otherwise only the snippet."""
    if payload.get("video_pages"):
        records = normalize_channel_payload(payload)
        for record in records:
            if record["record_type"] == "post" and record.get("author_handle") is None:
                snippet = (record.get("raw") or {}).get("snippet") or {}
                record["author_handle"] = snippet.get("channelTitle")
        return records

    records = []

    for entry in payload.get("responses") or []:
        for item in (entry.get("response") or {}).get("items") or []:
            video_id = (item.get("id") or {}).get("videoId")
            if not video_id:
                continue

            snippet = item.get("snippet") or {}
            post = post_record(
                PLATFORM,
                post_id=video_id,
                url=f"https://www.youtube.com/watch?v={video_id}",
                author_id=snippet.get("channelId"),
                author_handle=snippet.get("channelTitle"),
                created_at=to_utc(snippet.get("publishedAt")),
                title=snippet.get("title"),
                text_raw=snippet.get("description"),
                post_type="live"
                if snippet.get("liveBroadcastContent") in {"live", "upcoming"}
                else "video",
                raw=item,
            )
            post["extra"] = {"search_query": entry.get("query")}
            records.append(post)

    return records
