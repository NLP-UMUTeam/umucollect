from __future__ import annotations

from typing import Any

from umucollect.config.schema import SourceConfig
from umucollect.connectors.youtube.client import YouTubeClient
from umucollect.credentials import CredentialResolver


def run_youtube_search_source(
    source: SourceConfig,
    resolver: CredentialResolver,
) -> list[dict[str, Any]]:
    """Run a YouTube search source and return raw API responses.

    The function keeps the complete API response for each query instead of only
    returning items. This preserves pagination tokens, pageInfo, etags, and other
    metadata needed for reproducible collection.
    """
    if not source.credential:
        raise ValueError(f"Source {source.id!r} does not define a credential")

    credential = resolver.get(source.credential)

    if credential.provider != "youtube":
        raise ValueError(
            f"Credential {credential.id!r} is for provider "
            f"{credential.provider!r}, expected 'youtube'"
        )

    client = YouTubeClient(api_key=credential.value)

    queries = source.options.get("queries")
    if queries is None:
        query = source.options.get("query") or source.link
        queries = [query]

    max_results = int(source.options.get("max_results", 25))
    order = source.options.get("order", "relevance")
    published_after = source.options.get("published_after")
    language = source.options.get("language")

    responses: list[dict[str, Any]] = []

    for query in queries:
        data = client.search(
            query=query,
            max_results=max_results,
            order=order,
            video_only=True,
            published_after=str(published_after) if published_after else None,
            language=language,
        )

        responses.append(
            {
                "query": query,
                "response": data,
            }
        )

    return responses


def search_details(
    source: SourceConfig,
    resolver: CredentialResolver,
    responses: list[dict[str, Any]],
) -> dict[str, Any]:
    """Statistics and comments of the videos found (`details: true`), as in a channel source.

    search.list only returns the snippet (title, date, channel); videos.list adds views, likes
    and comments counts, and commentThreads the newest comments (`max_comments_per_video`).
    """
    from umucollect.connectors.youtube.channel import (
        MAX_PAGE_SIZE,
        VIDEO_PARTS,
        _collect_comments,
    )

    client = YouTubeClient(api_key=resolver.get(source.credential).value)
    video_ids: list[str] = []
    for entry in responses:
        for item in (entry.get("response") or {}).get("items") or []:
            video_id = (item.get("id") or {}).get("videoId")
            if video_id and video_id not in video_ids:
                video_ids.append(video_id)

    video_pages = [
        client.get(
            "videos", {"part": VIDEO_PARTS, "id": ",".join(video_ids[i : i + MAX_PAGE_SIZE])}
        )
        for i in range(0, len(video_ids), MAX_PAGE_SIZE)
    ]

    max_comments = int(source.options.get("max_comments_per_video", 0))
    comments = (
        {
            video_id: _collect_comments(
                client,
                video_id,
                max_threads=max_comments,
                include_replies=bool(source.options.get("include_replies", False)),
            )
            for video_id in video_ids
        }
        if max_comments
        else {}
    )

    return {"video_ids": video_ids, "video_pages": video_pages, "comments": comments}
