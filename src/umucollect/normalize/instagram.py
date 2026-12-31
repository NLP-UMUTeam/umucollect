"""Instagram: apify/instagram-scraper (profile, posts) and apify/instagram-comment-scraper."""

from __future__ import annotations

from typing import Any

from umucollect.normalize.common import (
    Picker,
    account_record,
    clean_mentions,
    co_authors,
    comment_record,
    mentions_in,
    post_record,
    to_bool,
    to_count,
    to_seconds,
    to_utc,
)

PLATFORM = "instagram"


def _post_type(item: dict[str, Any]) -> str | None:
    kind = item.get("type")
    product = item.get("productType")

    if kind == "Sidecar":
        return "carousel"
    if kind == "Video":
        return "reel" if product == "clips" else "video"
    if kind == "Image":
        return "image"

    return None


def normalize_profile(item: dict[str, Any]) -> dict[str, Any]:
    p = Picker(item)

    links = [link.get("url") for link in p.get("externalUrls") or [] if link.get("url")]
    if not links and p.get("externalUrl"):
        links = [item["externalUrl"]]
    p.use("externalUrl")

    return account_record(
        PLATFORM,
        account_id=p.get("id"),
        url=p.get("url"),
        handle=p.get("username"),
        display_name=p.get("fullName"),
        bio=p.get("biography"),
        links=links,
        followers=to_count(p.get("followersCount")),
        following=to_count(p.get("followsCount")),
        posts_count=to_count(p.get("postsCount")),
        verified=to_bool(p.get("verified")),
        category=p.get("businessCategoryName"),
        is_private=to_bool(p.get("private")),
        extra=p.extra(),
        raw=item,
    )


def _comment(
    item: dict[str, Any],
    *,
    post_id: str | None = None,
    parent_comment_id: str | None = None,
) -> dict[str, Any]:
    """Comment from latestComments (scraper) or from apify/instagram-comment-scraper."""
    p = Picker(item)
    owner = p.get("owner") or {}

    parent_url = p.get("parentCommentUrl")
    if parent_url and parent_comment_id is None and "/c/" in parent_url:
        parent_comment_id = parent_url.rstrip("/").split("/c/")[1].split("/")[0]

    p.use("ownerProfilePicUrl")  # third-party avatar: kept in raw, not downloaded

    return comment_record(
        PLATFORM,
        comment_id=p.get("id"),
        post_id=post_id,
        post_url=p.get("postUrl"),
        parent_comment_id=parent_comment_id,
        url=p.get("commentUrl"),
        author_id=owner.get("id"),
        author_handle=p.first("ownerUsername") or owner.get("username"),
        author_name=owner.get("full_name"),
        author_verified=to_bool(owner.get("is_verified")),
        created_at=to_utc(p.get("timestamp")),
        text_raw=p.get("text"),
        likes=to_count(p.get("likesCount")),
        replies_count=to_count(p.get("repliesCount")),
        mentions=clean_mentions(mentions_in(item.get("text"))),  # the Actor gives none
        extra=p.extra(),
        raw=item,
    )


def normalize_post(item: dict[str, Any]) -> list[dict[str, Any]]:
    """A post plus the comments embedded in it (latestComments and their replies)."""
    p = Picker(item)
    post_id = p.get("id")

    location = None
    if item.get("locationName") or item.get("locationId"):
        location = {"name": p.get("locationName"), "id": p.get("locationId")}
    p.use("locationName", "locationId")

    tagged = p.get("taggedUsers")
    tagged_users = (
        [user.get("username") or user.get("full_name") for user in tagged]
        if tagged is not None
        else None
    )

    post = post_record(
        PLATFORM,
        post_id=post_id,
        url=p.get("url"),
        author_id=p.get("ownerId"),
        author_handle=p.get("ownerUsername"),
        created_at=to_utc(p.get("timestamp")),
        text_raw=p.get("caption"),
        post_type=_post_type(item),
        is_pinned=to_bool(p.get("isPinned")),
        hashtags=p.get("hashtags"),
        mentions=clean_mentions(p.get("mentions")),
        tagged_users=tagged_users,
        collaborators=co_authors(
            [user.get("username") for user in p.get("coauthorProducers") or []],
            item.get("ownerUsername"),
        )
        if "coauthorProducers" in item
        else None,
        location=location,
        music=p.get("musicInfo"),
        is_paid=to_bool(p.get("paidPartnership")),
        duration_s=to_seconds(p.get("videoDuration")),
        comments_disabled=to_bool(p.get("isCommentsDisabled")),
        metrics={
            "likes": to_count(p.get("likesCount")),
            "comments": to_count(p.get("commentsCount")),
            "views": to_count(p.get("videoViewCount")),
            "plays": to_count(p.get("videoPlayCount")),
        },
        extra={},
        raw=item,
    )
    p.use("type", "productType", "latestComments")
    post["extra"] = p.extra()

    records = [post]

    for comment in item.get("latestComments") or []:
        records.append(_comment(comment, post_id=post_id))

        for reply in comment.get("replies") or []:
            records.append(_comment(reply, post_id=post_id, parent_comment_id=comment.get("id")))

    return records


def normalize_scraper_item(item: dict[str, Any]) -> list[dict[str, Any]]:
    """apify/instagram-scraper: profile (`details`), post (`posts`) or comment (`comments`)."""
    if item.get("error"):
        return []

    if "username" in item and "followersCount" in item:
        return [normalize_profile(item)]

    # resultsType `comments`: the same comment format as apify/instagram-comment-scraper.
    if "postUrl" in item and "shortCode" not in item:
        return normalize_comment_scraper_item(item)

    if item.get("id"):
        return normalize_post(item)

    return []


def normalize_comment_scraper_item(item: dict[str, Any]) -> list[dict[str, Any]]:
    """apify/instagram-comment-scraper: one comment or reply per item."""
    if item.get("error") or not item.get("id"):
        return []

    return [_comment(item)]
