from __future__ import annotations

from typing import Any


def normalize_instagram_profile_item(
    item: dict[str, Any],
    *,
    source_id: str,
) -> dict[str, Any] | None:
    """Normalize one Instagram profile/details item returned by Apify."""
    if item.get("error"):
        return {
            "id": f"instagram:error:{source_id}:{item.get('error')}",
            "platform": "instagram",
            "source_id": source_id,
            "type": "error",
            "provider_id": None,
            "url": item.get("url"),
            "title": None,
            "description": item.get("errorDescription"),
            "published_at": None,
            "author": None,
            "metrics": {},
            "media": {},
            "raw": item,
        }

    username = item.get("username")
    if not username:
        return None

    return {
        "id": f"instagram:profile:{username}",
        "platform": "instagram",
        "source_id": source_id,
        "type": "profile",
        "provider_id": username,
        "url": item.get("url") or f"https://www.instagram.com/{username}/",
        "title": item.get("fullName") or username,
        "description": item.get("biography"),
        "published_at": None,
        "author": {
            "id": item.get("id"),
            "username": username,
            "name": item.get("fullName") or username,
            "url": item.get("url") or f"https://www.instagram.com/{username}/",
        },
        "metrics": {
            "followers": item.get("followersCount"),
            "following": item.get("followsCount"),
            "posts": item.get("postsCount"),
        },
        "media": {
            "profile_pic_url": item.get("profilePicUrl"),
        },
        "raw": item,
    }


def normalize_instagram_post_item(
    item: dict[str, Any],
    *,
    source_id: str,
) -> dict[str, Any] | None:
    """Normalize one Instagram post item returned by Apify."""
    if item.get("error"):
        return {
            "id": f"instagram:error:{source_id}:{item.get('error')}",
            "platform": "instagram",
            "source_id": source_id,
            "type": "error",
            "provider_id": None,
            "url": item.get("url"),
            "title": None,
            "description": item.get("errorDescription"),
            "published_at": None,
            "author": None,
            "metrics": {},
            "media": {},
            "raw": item,
        }

    provider_id = item.get("id")
    if not provider_id:
        return None

    caption = item.get("caption") or ""
    owner_username = item.get("ownerUsername")

    return {
        "id": f"instagram:post:{provider_id}",
        "platform": "instagram",
        "source_id": source_id,
        "type": "post",
        "provider_id": provider_id,
        "url": item.get("url"),
        "title": caption[:120] if caption else None,
        "description": caption,
        "published_at": item.get("timestamp"),
        "author": {
            "id": item.get("ownerId"),
            "username": owner_username,
            "name": item.get("ownerFullName"),
            "url": (
                f"https://www.instagram.com/{owner_username}/"
                if owner_username
                else None
            ),
        },
        "metrics": {
            "likes": item.get("likesCount"),
            "comments": item.get("commentsCount"),
        },
        "media": {
            "type": item.get("type"),
            "short_code": item.get("shortCode"),
            "display_url": item.get("displayUrl"),
            "images": item.get("images", []),
            "product_type": item.get("productType"),
            "alt": item.get("alt"),
            "child_posts_count": len(item.get("childPosts", [])),
        },
        "raw": item,
    }


def normalize_instagram_raw(
    raw_payload: dict[str, Any],
) -> list[dict[str, Any]]:
    """Normalize a UMUCollect Instagram Apify raw payload."""
    source_id = raw_payload["source_id"]
    rows: list[dict[str, Any]] = []

    for run in raw_payload.get("runs", []):
        results_type = run.get("resultsType")

        for item in run.get("items", []):
            if results_type == "details":
                row = normalize_instagram_profile_item(
                    item,
                    source_id=source_id,
                )
            elif results_type == "posts":
                row = normalize_instagram_post_item(
                    item,
                    source_id=source_id,
                )
            else:
                row = None

            if row is not None:
                row["collection"] = {
                    "results_type": results_type,
                    "actor_id": run.get("actor_id"),
                }
                rows.append(row)

    return rows