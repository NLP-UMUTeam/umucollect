"""TikTok: clockworks/tiktok-scraper (videos, author profile, comments in a linked dataset)."""

from __future__ import annotations

from typing import Any

from umucollect.normalize.common import (
    Picker,
    account_record,
    comment_record,
    post_record,
    to_bool,
    to_count,
    to_seconds,
    to_utc,
)

PLATFORM = "tiktok"


def normalize_author(author: dict[str, Any]) -> dict[str, Any]:
    p = Picker(author)
    bio_link = p.get("bioLink")

    return account_record(
        PLATFORM,
        account_id=p.get("id"),
        url=p.get("profileUrl"),
        handle=p.get("name"),
        display_name=p.get("nickName"),
        bio=p.get("signature"),
        links=[bio_link] if bio_link else [],
        followers=to_count(p.get("fans")),
        following=to_count(p.get("following")),
        posts_count=to_count(p.get("video")),
        total_likes=to_count(p.get("heart")),
        created_at=to_utc(p.get("createTime")),
        verified=to_bool(p.get("verified")),
        is_private=to_bool(p.get("privateAccount")),
        extra=p.extra(),
        raw=author,
    )


def _is_paid(item: dict[str, Any]) -> bool | None:
    values = [item.get("isAd"), item.get("isSponsored")]
    if all(value is None for value in values):
        return None
    return any(bool(value) for value in values)


def normalize_video(item: dict[str, Any]) -> list[dict[str, Any]]:
    if item.get("error") or not item.get("id"):
        return []

    p = Picker(item)
    author = p.get("authorMeta") or {}
    video_meta = p.get("videoMeta") or {}
    location = p.get("locationMeta") or None
    mentions = [mention.lstrip("@") for mention in p.get("mentions") or []]
    p.use("isAd", "isSponsored", "isSlideshow", "createTime")

    post = post_record(
        PLATFORM,
        post_id=str(p.get("id")),
        url=p.get("webVideoUrl"),
        author_id=author.get("id"),
        author_handle=author.get("name"),
        created_at=to_utc(item.get("createTimeISO") or item.get("createTime")),
        text_raw=p.get("text"),
        lang=p.get("textLanguage"),
        post_type="carousel" if item.get("isSlideshow") else "video",
        is_pinned=to_bool(p.get("isPinned")),
        hashtags=[tag.get("name") for tag in p.get("hashtags") or []],
        mentions=mentions,
        location=location,
        music=p.get("musicMeta"),
        is_paid=_is_paid(item),
        duration_s=to_seconds(video_meta.get("duration")),
        metrics={
            "likes": to_count(p.get("diggCount")),
            "comments": to_count(p.get("commentCount")),
            "shares": to_count(p.get("shareCount")),
            "reposts": to_count(p.get("repostCount")),
            "views": to_count(p.get("playCount")),
            "saves": to_count(p.get("collectCount")),
        },
        raw=item,
    )
    p.use("createTimeISO")
    post["extra"] = p.extra()

    records = [post]
    if author.get("id"):
        records.append(normalize_author(author))

    return records


def normalize_comment(item: dict[str, Any]) -> list[dict[str, Any]]:
    """An item of the comments dataset linked by `commentsDatasetUrl`."""
    if not item.get("cid"):
        return []

    p = Picker(item)
    video_url = p.get("videoWebUrl") or ""
    p.use("avatarThumbnail", "createTime", "createTimeISO")  # avatar: third party, raw only

    comment = comment_record(
        PLATFORM,
        comment_id=str(p.get("cid")),
        post_id=video_url.rstrip("/").split("/")[-1] or None,
        post_url=video_url or None,
        parent_comment_id=p.get("repliesToId"),
        author_id=p.get("uid"),
        author_handle=p.get("uniqueId"),
        created_at=to_utc(item.get("createTimeISO") or item.get("createTime")),
        text_raw=p.get("text"),
        likes=to_count(p.get("diggCount")),
        replies_count=to_count(p.get("replyCommentTotal")),
        liked_by_creator=to_bool(p.get("likedByAuthor")),
        is_pinned=to_bool(p.get("pinnedByAuthor")),
        mentions=p.get("mentions"),
        raw=item,
    )
    comment["extra"] = p.extra()
    return [comment]
