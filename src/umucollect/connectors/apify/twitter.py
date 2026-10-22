from __future__ import annotations

from typing import Any

from umucollect.config.schema import SourceConfig
from umucollect.connectors.apify.client import ApifyClient, run_limits
from umucollect.credentials import CredentialResolver

DEFAULT_TWITTER_ACTOR_ID = "61RPP7dywgiy0JPD0"


def run_twitter_apify_source(
    source: SourceConfig,
    resolver: CredentialResolver,
) -> dict[str, Any]:
    """Run Twitter/X collection via Apify.

    If options.input is provided, it is sent as-is to the Actor.
    This preserves compatibility with legacy Apify Actor inputs.
    """
    if not source.credential:
        raise ValueError(f"Source {source.id!r} does not define a credential")

    credential = resolver.get(source.credential)

    if credential.provider != "apify":
        raise ValueError(
            f"Credential {credential.id!r} is for provider "
            f"{credential.provider!r}, expected 'apify'"
        )

    actor_id = source.options.get("actor_id", DEFAULT_TWITTER_ACTOR_ID)
    timeout_seconds = int(source.options.get("timeout_seconds", 300))

    actor_input = source.options.get("input")
    if actor_input is None:
        actor_input = {
            "customMapFunction": "(object) => { return {...object} }",
            "twitterHandles": [_handle_from_link(source.link)],
            "includeSearchTerms": False,
            "maxItems": int(source.options.get("max_items", 10)),
            "onlyImage": False,
            "onlyQuote": False,
            "onlyTwitterBlue": False,
            "onlyVerifiedUsers": False,
            "onlyVideo": False,
            "sort": "Latest + Top",
        }

    client = ApifyClient(token=credential.value)

    result = client.run_actor(
        actor_id=actor_id,
        actor_input=actor_input,
        timeout_seconds=timeout_seconds,
        **run_limits(source.options),
    )

    return {
        "actor_id": actor_id,
        "link": source.link,
        "input": actor_input,
        "items": result.items,
        "apify_run": result.run,
    }


def _handle_from_link(link: str) -> str:
    cleaned = link.split("?")[0].rstrip("/")
    return cleaned.split("/")[-1].lstrip("@")
