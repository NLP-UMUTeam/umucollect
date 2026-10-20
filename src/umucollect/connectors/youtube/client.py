from __future__ import annotations

from typing import Any

from umucollect.io.http import ipv4_session

YOUTUBE_API_BASE_URL = "https://www.googleapis.com/youtube/v3"


class YouTubeApiError(RuntimeError):
    """Raised when the YouTube Data API request fails."""


class YouTubeClient:
    """Minimal YouTube Data API v3 client."""

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.session = ipv4_session()

    def get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{YOUTUBE_API_BASE_URL}/{endpoint.lstrip('/')}"

        response = self.session.get(
            url,
            params={
                **params,
                "key": self.api_key,
            },
            timeout=30,
        )

        if not response.ok:
            raise YouTubeApiError(
                f"YouTube API request failed "
                f"with status {response.status_code}: {response.text}"
            )

        return response.json()

    def search(
        self,
        query: str,
        max_results: int = 25,
        order: str = "relevance",
        video_only: bool = True,
        published_after: str | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "part": "snippet",
            "q": query,
            "maxResults": max_results,
            "order": order,
        }
        if published_after:
            # RFC 3339; a plain date (YYYY-MM-DD) means midnight UTC.
            params["publishedAfter"] = (
                published_after if "T" in published_after else f"{published_after}T00:00:00Z"
            )
        if language:
            params["relevanceLanguage"] = language

        if video_only:
            params["type"] = "video"

        return self.get("search", params)