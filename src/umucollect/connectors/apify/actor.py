from __future__ import annotations

from typing import Any

from umucollect.config.schema import SourceConfig
from umucollect.connectors.apify.client import ApifyApiError, ApifyClient, run_limits
from umucollect.credentials import CredentialResolver

LINKED_DATASET_SUFFIX = "DatasetUrl"


def fetch_linked_datasets(
    client: ApifyClient,
    items: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Fetch the extra datasets an Actor links from its items.

    Some Actors store part of their output in separate datasets and only put a link in each
    item (e.g. clockworks/tiktok-scraper puts comments behind `commentsDatasetUrl`). Those
    datasets are temporary in Apify, so they are read now and kept in the raw payload:

        {"commentsDatasetUrl": {"<url>": {"items": [...]}}}

    Only top-level fields ending in `DatasetUrl` are followed. A dataset that cannot be read
    is kept with its error instead of failing the whole collection.
    """
    linked: dict[str, dict[str, Any]] = {}

    for item in items:
        for key, url in item.items():
            if not key.endswith(LINKED_DATASET_SUFFIX) or not isinstance(url, str) or not url:
                continue

            datasets = linked.setdefault(key, {})
            if url in datasets:
                continue

            try:
                datasets[url] = {"items": client.get_dataset_items_by_url(url)}
            except (ApifyApiError, OSError) as error:
                datasets[url] = {"items": [], "error": str(error)[:500]}

    return linked


def run_apify_actor_source(
    source: SourceConfig,
    resolver: CredentialResolver,
) -> dict[str, Any]:
    """Run an Apify Actor source and return raw dataset items (plus linked datasets)."""
    if not source.credential:
        raise ValueError(f"Source {source.id!r} does not define a credential")

    credential = resolver.get(source.credential)

    if credential.provider != "apify":
        raise ValueError(
            f"Credential {credential.id!r} is for provider "
            f"{credential.provider!r}, expected 'apify'"
        )

    actor_id = source.options.get("actor_id") or source.link
    actor_input = source.options.get("input", {})
    timeout_seconds = int(source.options.get("timeout_seconds", 300))

    memory_mbytes = source.options.get("memory_mbytes")
    if memory_mbytes is not None:
        memory_mbytes = int(memory_mbytes)

    client = ApifyClient(token=credential.value)

    result = client.run_actor(
        actor_id=actor_id,
        actor_input=actor_input,
        timeout_seconds=timeout_seconds,
        memory_mbytes=memory_mbytes,
        **run_limits(source.options),
    )
    items = result.items

    return {
        "actor_id": actor_id,
        "input": actor_input,
        "items": items,
        "linked_datasets": fetch_linked_datasets(client, items),
        "apify_run": result.run,
    }
