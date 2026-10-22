"""TikTok: clockworks/tiktok-scraper (videos, author profile, comments in a linked dataset)."""

from __future__ import annotations

import re
from typing import Any

from umucollect.normalize.common import (
    Picker,
    account_record,
    clean_mentions,
    comment_record,
    post_record,
    to_bool,
    to_count,
    to_seconds,
    to_utc,
)

PLATFORM = "tiktok"

# TikTok's own emoticons arrive in the text as "[Name]" (in the commenter's language, e.g.
# "[Conmovedor]", "[Ojos de corazón]", "[Roze hart]"). The Actor also lists them as mentions.
EMOTE_PATTERN = re.compile(r"\[([^\[\]\n]{1,40})\]")


def tiktok_mentions(item: dict[str, Any]) -> list[str]:
    """Accounts really mentioned, without "@" and without repeats, in order.

    From the Actor's structured `detailedMentions`: real mentions have the id of the account
    (`id` in videos, `userId` in comments) and TikTok emoticons have it empty. Videos also give
    the username (`name`); comments only the display name (`nickName`). Without
    `detailedMentions`, the `mentions` strings that start with "@" (never "[...]").
    """
    detailed = item.get("detailedMentions")
    if detailed is not None:
        names = [
            mention.get("name") or mention.get("nickName")
            for mention in detailed
            if mention.get("id") or mention.get("userId")
        ]
    else:
        names = [
            mention[1:]
            for mention in item.get("mentions") or []
            if isinstance(mention, str) and mention.startswith("@")
        ]
    return clean_mentions(names) or []


def tiktok_emotes(text: str | None) -> list[str]:
    """TikTok emoticons in the text, in order and with repeats (repeating one adds emphasis)."""
    return EMOTE_PATTERN.findall(text or "")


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
    p.use("mentions")  # replaced by tiktok_mentions(); detailedMentions stays in extra (ids)
    mentions = tiktok_mentions(item)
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
        emotes=tiktok_emotes(p.get("text")),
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
    p.use("mentions")  # replaced by tiktok_mentions(); detailedMentions stays in extra (ids)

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
        mentions=tiktok_mentions(item),
        emotes=tiktok_emotes(item.get("text")),
        raw=item,
    )
    comment["extra"] = p.extra()
    return [comment]
