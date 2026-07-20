from __future__ import annotations

from typing import Any


def normalize_twitter_item(
    item: dict[str, Any],
    *,
    source_id: str,
) -> dict[str, Any] | None:
    """Normalize one Twitter/X item returned by an Apify Actor.

    Different Twitter/X Apify Actors expose slightly different field names.
    This normalizer is intentionally tolerant and keeps the full raw item.
    """
    if item.get("error"):
        return {
            "id": f"twitter:error:{source_id}:{item.get('error')}",
            "platform": "twitter",
            "source_id": source_id,
            "type": "error",
            "provider_id": None,
            "url": item.get("url"),
            "title": None,
            "description": item.get("errorDescription") or item.get("error"),
            "published_at": None,
            "author": None,
            "metrics": {},
            "media": {},
            "raw": item,
        }

    provider_id = (
        item.get("id")
        or item.get("tweetId")
        or item.get("tweet_id")
        or item.get("rest_id")
    )

    url = item.get("url") or item.get("twitterUrl") or item.get("link")

    if provider_id is None and url:
        provider_id = url.rstrip("/").split("/")[-1]

    if provider_id is None:
        return None

    text = (
        item.get("text")
        or item.get("fullText")
        or item.get("full_text")
        or item.get("content")
        or ""
    )

    created_at = (
        item.get("createdAt")
        or item.get("created_at")
        or item.get("timestamp")
        or item.get("date")
    )

    author = item.get("author") or item.get("user") or {}

    author_username = (
        item.get("authorUsername")
        or item.get("username")
        or author.get("userName")
        or author.get("username")
        or author.get("screen_name")
    )

    author_name = (
        item.get("authorName")
        or item.get("name")
        or author.get("name")
        or author.get("displayName")
    )

    author_id = (
        item.get("authorId")
        or item.get("userId")
        or author.get("id")
        or author.get("id_str")
        or author.get("rest_id")
    )

    return {
        "id": f"twitter:post:{provider_id}",
        "platform": "twitter",
        "source_id": source_id,
        "type": "post",
        "provider_id": str(provider_id),
        "url": url,
        "title": text[:120] if text else None,
        "description": text,
        "published_at": created_at,
        "author": {
            "id": author_id,
            "username": author_username,
            "name": author_name,
            "url": (
                f"https://x.com/{author_username}"
                if author_username
                else None
            ),
        },
        "metrics": {
            "likes": (
                item.get("likeCount")
                or item.get("likes")
                or item.get("favorite_count")
                or item.get("favoriteCount")
            ),
            "retweets": (
                item.get("retweetCount")
                or item.get("retweets")
                or item.get("retweet_count")
            ),
            "replies": (
                item.get("replyCount")
                or item.get("replies")
                or item.get("reply_count")
            ),
            "quotes": (
                item.get("quoteCount")
                or item.get("quotes")
                or item.get("quote_count")
            ),
            "views": (
                item.get("viewCount")
                or item.get("views")
                or item.get("impressionCount")
            ),
        },
        "media": {
            "images": item.get("images") or item.get("photos") or [],
            "videos": item.get("videos") or [],
            "media": item.get("media") or [],
        },
        "raw": item,
    }


def normalize_twitter_raw(
    raw_payload: dict[str, Any],
) -> list[dict[str, Any]]:
    """Normalize a UMUCollect Twitter/X Apify raw payload."""
    source_id = raw_payload["source_id"]
    rows: list[dict[str, Any]] = []

    for item in raw_payload.get("items", []):
        row = normalize_twitter_item(item, source_id=source_id)

        if row is not None:
            row["collection"] = {
                "actor_id": raw_payload.get("actor_id"),
                "input": raw_payload.get("input"),
            }
            rows.append(row)

    return rows