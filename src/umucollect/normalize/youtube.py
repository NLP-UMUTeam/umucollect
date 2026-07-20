from __future__ import annotations

from typing import Any


def normalize_youtube_search_item(
    item: dict[str, Any],
    *,
    source_id: str,
) -> dict[str, Any] | None:
    """Normalize one YouTube search.list item into a common social item.

    The input is a raw item returned by the YouTube Data API search.list
    endpoint. For now, this normalizer focuses on video results.
    """
    item_id = item.get("id", {})
    snippet = item.get("snippet", {})

    video_id = item_id.get("videoId")

    if not video_id:
        return None

    channel_id = snippet.get("channelId")
    published_at = snippet.get("publishedAt")
    title = snippet.get("title")
    description = snippet.get("description")
    channel_title = snippet.get("channelTitle")

    return {
        "id": f"youtube:video:{video_id}",
        "platform": "youtube",
        "source_id": source_id,
        "type": "video",
        "provider_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "title": title,
        "description": description,
        "published_at": published_at,
        "author": {
            "id": channel_id,
            "name": channel_title,
            "url": (
                f"https://www.youtube.com/channel/{channel_id}"
                if channel_id
                else None
            ),
        },
        "metrics": {},
        "media": {
            "thumbnails": snippet.get("thumbnails", {}),
        },
        "raw": item,
    }


def normalize_youtube_search_response(
    response: dict[str, Any],
    *,
    source_id: str,
) -> list[dict[str, Any]]:
    """Normalize one raw YouTube search API response."""
    rows: list[dict[str, Any]] = []

    for item in response.get("items", []):
        row = normalize_youtube_search_item(item, source_id=source_id)

        if row is not None:
            rows.append(row)

    return rows


def normalize_youtube_search_raw(
    raw_payload: dict[str, Any],
) -> list[dict[str, Any]]:
    """Normalize a UMUCollect YouTube search raw payload.

    Expected input shape:

    {
        "source_id": "...",
        "responses": [
            {
                "query": "...",
                "response": {
                    "items": [...]
                }
            }
        ]
    }
    """
    source_id = raw_payload["source_id"]
    rows: list[dict[str, Any]] = []

    for entry in raw_payload.get("responses", []):
        query = entry.get("query")
        response = entry.get("response", {})

        for row in normalize_youtube_search_response(
            response,
            source_id=source_id,
        ):
            row["collection"] = {
                "query": query,
            }
            rows.append(row)

    return rows