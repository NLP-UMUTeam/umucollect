from __future__ import annotations

from typing import Any

from umucollect.config.schema import SourceConfig
from umucollect.connectors.apify.client import ApifyClient
from umucollect.credentials import CredentialResolver


def run_apify_actor_source(
    source: SourceConfig,
    resolver: CredentialResolver,
) -> dict[str, Any]:
    """Run an Apify Actor source and return raw dataset items."""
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

    items = client.run_actor_sync_get_dataset_items(
        actor_id=actor_id,
        actor_input=actor_input,
        timeout_seconds=timeout_seconds,
        memory_mbytes=memory_mbytes,
    )

    return {
        "actor_id": actor_id,
        "input": actor_input,
        "items": items,
    }