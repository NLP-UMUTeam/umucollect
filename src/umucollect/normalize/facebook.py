"""Facebook: apify/facebook-pages-scraper, -posts-scraper and -comments-scraper.

The comments normalizer is written from the Actor's documented fields but not verified with real
data yet: the bbk posts used in the tests have no comments.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from umucollect.normalize.common import (
    Picker,
    account_record,
    clean_mentions,
    co_authors,
    comment_record,
    mentions_in,
    post_record,
    to_count,
    to_seconds,
    to_utc,
)

PLATFORM = "facebook"
REACTION_TYPES = ("Like", "Love", "Haha", "Wow", "Sad", "Angry", "Care")


def normalize_page(item: dict[str, Any]) -> list[dict[str, Any]]:
    if item.get("error") or not (item.get("pageId") or item.get("facebookId")):
        return []

    p = Picker(item)

    talking_about = None
    for line in p.get("info") or []:
        match = re.search(r"([\d.,]+)\s+talking about this", line)
        if match:
            talking_about = to_count(match.group(1).replace(".", "").replace(",", ""))

    # `likes` (old page likes) is no longer shown by Facebook: the Actor returns 0, which is
    # not a real zero, so it is normalized as null.
    p.use("likes", "facebookId", "website", "profilePictureUrl", "coverPhotoUrl", "profilePhoto")

    return [
        account_record(
            PLATFORM,
            account_id=str(item.get("pageId") or item.get("facebookId")),
            url=p.first("pageUrl", "facebookUrl"),
            handle=p.get("pageName"),
            display_name=p.get("title"),
            bio=p.get("intro"),
            links=p.get("websites") or ([item["website"]] if item.get("website") else []),
            followers=to_count(p.get("followers")),
            following=to_count(p.get("followings")),
            total_likes=None,
            talking_about=talking_about,
            created_at=to_utc(p.get("creation_date")),
            category=p.get("category"),
            contact_email=p.get("email"),
            extra=p.extra(),
            raw=item,
        )
    ]


def _post_type(item: dict[str, Any]) -> str:
    media = [entry for entry in item.get("media") or [] if entry.get("__typename")]
    kinds = [entry["__typename"] for entry in media]

    if "Video" in kinds:
        return "reel" if "/reel/" in (item.get("url") or "") else "video"
    if len(kinds) > 1:
        return "carousel"
    if kinds == ["Photo"]:
        return "image"

    return "text"


def _hashtags(references: list[dict[str, Any]] | None) -> list[str]:
    tags = []
    for reference in references or []:
        match = re.search(r"/hashtag/([^/?#]+)", reference.get("url") or "")
        if match:
            tags.append(match.group(1))
    return tags


def _duration(item: dict[str, Any]) -> float | None:
    for entry in item.get("media") or []:
        millis = entry.get("playable_duration_in_ms")
        if millis is not None:
            return to_seconds(millis, unit="ms")
    return None


def _page_name(profile: dict[str, Any]) -> str | None:
    """Page name of a profile ("los40" from https://www.facebook.com/los40), as `author_handle`;
    its display name if the URL has none."""
    url = profile.get("url") or profile.get("profile_url") or ""
    path = urlparse(url).path.strip("/") if "facebook.com/" in url else ""
    name = path.rsplit("/", 1)[-1]
    if name and name != "profile.php":
        return name
    return profile.get("short_name") or profile.get("name") or profile.get("id")


def normalize_post(item: dict[str, Any]) -> list[dict[str, Any]]:
    if item.get("error") or not item.get("postId"):
        return []

    p = Picker(item)
    user = p.get("user") or {}
    text = p.get("text")

    # Facebook only lists the reaction types a post has: a missing type is a real 0.
    reactions = {
        kind.lower(): to_count(item.get(f"reaction{kind}Count")) or 0 for kind in REACTION_TYPES
    }
    p.use(*(f"reaction{kind}Count" for kind in REACTION_TYPES), "media", "timestamp")

    collaborators = p.get("collaborators")

    post = post_record(
        PLATFORM,
        post_id=str(p.get("postId")),
        url=p.first("url", "topLevelUrl"),
        author_id=user.get("id"),
        author_handle=p.get("pageName"),
        created_at=to_utc(item.get("time") or item.get("timestamp")),
        text_raw=text,
        post_type=_post_type(item),
        hashtags=_hashtags(p.get("textReferences")),
        mentions=clean_mentions(mentions_in(text)),
        collaborators=(
            co_authors([_page_name(c) for c in collaborators], item.get("pageName"))
            if collaborators is not None
            else None
        ),
        music=p.get("musicInfo"),
        is_paid=p.get("paidPartnership"),
        duration_s=_duration(item),
        metrics={
            "likes": to_count(p.get("likes")),
            "reactions": reactions,
            "reactions_top": to_count(p.get("topReactionsCount")),
            # The posts Actor does not return the number of comments.
            "comments": to_count(p.get("comments")),
            "shares": to_count(p.get("shares")),
            "views": to_count(p.first("viewsCount", "videoPostViewCount")),
        },
        raw=item,
    )
    p.use("time", "topLevelUrl")
    post["extra"] = p.extra()
    return [post]


def normalize_comment(item: dict[str, Any]) -> list[dict[str, Any]]:
    """apify/facebook-comments-scraper item (not verified with real data yet)."""
    if item.get("error") or not (item.get("id") or item.get("commentId")):
        return []

    p = Picker(item)
    comment_id = str(p.first("id", "commentId"))
    p.use("profilePicture")

    comment = comment_record(
        PLATFORM,
        comment_id=comment_id,
        post_url=p.first("facebookUrl", "postUrl", "inputUrl"),
        parent_comment_id=p.first("replyToCommentId", "parentCommentId"),
        depth=to_count(p.get("threadingDepth")),
        url=p.get("commentUrl"),
        author_id=p.get("profileId"),
        author_name=p.get("profileName"),
        created_at=to_utc(p.first("date", "createdTime")),
        text_raw=p.get("text"),
        likes=to_count(p.get("likesCount")),
        replies_count=to_count(p.get("commentsCount")),
        mentions=clean_mentions(mentions_in(item.get("text"))),
        raw=item,
    )
    comment["extra"] = p.extra()
    return [comment]
