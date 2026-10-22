from __future__ import annotations

from typing import Any

from umucollect.config.schema import SourceConfig
from umucollect.connectors.apify.client import ApifyClient, run_limits
from umucollect.credentials import CredentialResolver

INSTAGRAM_SCRAPER_ACTOR_ID = "apify/instagram-scraper"
DEFAULT_MAX_ITEMS = 10


def determine_instagram_result_types(link: str) -> list[dict[str, Any]]:
    """Determine which Instagram scraper runs are needed for a link.

    Profile URLs collect profile details.
    Post and reel URLs collect the post/reel item plus comments.
    """
    if "/p/" in link or "/reel/" in link:
        return [
            {
                "resultsType": "posts",
                "resultsLimit": 1,
            },
            {
                "resultsType": "comments",
                "resultsLimit": DEFAULT_MAX_ITEMS,
            },
        ]

    return [
        {
            "resultsType": "details",
            "resultsLimit": 1,
        }
    ]


def run_instagram_apify_source(
    source: SourceConfig,
    resolver: CredentialResolver,
) -> dict[str, Any]:
    """Run Instagram collection via Apify.

    This mirrors the old PHP behaviour:
    - profile link -> details
    - post/reel link -> posts + comments
    """
    if not source.credential:
        raise ValueError(f"Source {source.id!r} does not define a credential")

    credential = resolver.get(source.credential)

    if credential.provider != "apify":
        raise ValueError(
            f"Credential {credential.id!r} is for provider "
            f"{credential.provider!r}, expected 'apify'"
        )

    link = source.link
    actor_id = source.options.get("actor_id", INSTAGRAM_SCRAPER_ACTOR_ID)
    add_parent_data = bool(source.options.get("add_parent_data", False))
    max_items = int(source.options.get("max_items", DEFAULT_MAX_ITEMS))
    timeout_seconds = int(source.options.get("timeout_seconds", 300))

    client = ApifyClient(token=credential.value)

    explicit_input = source.options.get("input")
    if explicit_input:
        result = client.run_actor(
            actor_id=actor_id,
            actor_input=explicit_input,
            timeout_seconds=timeout_seconds,
            **run_limits(source.options),
        )

        return {
            "actor_id": actor_id,
            "link": link,
            "runs": [
                {
                    "actor_id": actor_id,
                    "resultsType": explicit_input.get("resultsType"),
                    "resultsLimit": explicit_input.get("resultsLimit"),
                    "input": explicit_input,
                    "items": result.items,
                    "apify_run": result.run,
                }
            ],
        }

    runs: list[dict[str, Any]] = []

    for run_config in determine_instagram_result_types(link):
        results_type = run_config["resultsType"]
        results_limit = run_config["resultsLimit"]

        if results_type == "comments":
            results_limit = max_items

        actor_input = {
            "addParentData": add_parent_data,
            "directUrls": [link],
            "resultsLimit": results_limit,
            "resultsType": results_type,
        }

        result = client.run_actor(
            actor_id=actor_id,
            actor_input=actor_input,
            timeout_seconds=timeout_seconds,
            **run_limits(source.options),
        )

        runs.append(
            {
                "actor_id": actor_id,
                "resultsType": results_type,
                "resultsLimit": results_limit,
                "input": actor_input,
                "items": result.items,
                "apify_run": result.run,
            }
        )

    return {
        "actor_id": actor_id,
        "link": link,
        "runs": runs,
    }
