from __future__ import annotations

from typing import Any

import requests

APIFY_API_BASE_URL = "https://api.apify.com/v2"


class ApifyApiError(RuntimeError):
    """Raised when an Apify API request fails."""


class ApifyClient:
    """Minimal Apify API client for synchronous Actor runs."""

    def __init__(self, token: str):
        self.token = token

    def run_actor_sync_get_dataset_items(
        self,
        actor_id: str,
        actor_input: dict[str, Any] | None = None,
        *,
        timeout_seconds: int = 300,
        memory_mbytes: int | None = None,
    ) -> list[dict[str, Any]]:
        """Run an Actor synchronously and return default dataset items.

        This uses Apify's run-sync-get-dataset-items endpoint.
        """
        actor_api_id = actor_id.replace("/", "~")

        url = (
            f"{APIFY_API_BASE_URL}/acts/"
            f"{actor_api_id}/run-sync-get-dataset-items"
        )

        params: dict[str, Any] = {
            "token": self.token,
            "format": "json",
        }

        if memory_mbytes is not None:
            params["memory"] = memory_mbytes

        response = requests.post(
            url,
            params=params,
            json=actor_input or {},
            timeout=timeout_seconds,
        )

        if not response.ok:
            raise ApifyApiError(
                f"Apify API request failed with status "
                f"{response.status_code}: {response.text}"
            )

        data = response.json()

        if not isinstance(data, list):
            raise ApifyApiError(
                f"Expected Apify dataset items list, got {type(data).__name__}"
            )

        return data

    def get_dataset_items_by_url(
        self,
        url: str,
        *,
        timeout_seconds: int = 120,
    ) -> list[dict[str, Any]]:
        """Read all items of a dataset given its API URL (e.g. an Actor's commentsDatasetUrl)."""
        response = requests.get(
            url,
            params={"format": "json", "clean": "true"},
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=timeout_seconds,
        )

        if not response.ok:
            raise ApifyApiError(
                f"Apify dataset request failed with status "
                f"{response.status_code}: {response.text}"
            )

        data = response.json()

        if not isinstance(data, list):
            raise ApifyApiError(
                f"Expected Apify dataset items list, got {type(data).__name__}"
            )

        return data