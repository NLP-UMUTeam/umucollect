from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig
from umucollect.connectors.youtube import run_youtube_search_source
from umucollect.connectors.apify import (
    run_apify_actor_source,
    run_instagram_apify_source,
    run_twitter_apify_source,
)
from umucollect.credentials import CredentialResolver
from umucollect.io.json import write_json
from umucollect.pipeline.sources import select_sources


def _format_path(template: str, base: str) -> Path:
    return Path(template.format(base=base))


def _raw_source_dir(config: UMUCollectProjectConfig, source: SourceConfig) -> Path:
    base = config.paths.base
    raw_root = _format_path(config.storage.raw.path, base=base)
    return raw_root / source.id


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def collect_source_raw(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
) -> Path:
    """Collect one source and persist raw connector output as JSON."""
    resolver = CredentialResolver(config.credentials)

    if source.platform == "youtube" and source.backend == "api":
        responses = run_youtube_search_source(source, resolver)
        filename = "search_raw.json"

        payload: dict[str, Any] = {
            "source_id": source.id,
            "platform": source.platform,
            "backend": source.backend,
            "link": source.link,
            "credential": source.credential,
            "options": source.options,
            "collected_at": _utc_now_iso(),
            "responses": responses,
        }

    elif source.platform == "instagram" and source.backend == "apify":
        result = run_instagram_apify_source(source, resolver)
        filename = "instagram_raw.json"

        payload = {
            "source_id": source.id,
            "platform": source.platform,
            "backend": source.backend,
            "link": source.link,
            "credential": source.credential,
            "options": source.options,
            "collected_at": _utc_now_iso(),
            "actor_id": result["actor_id"],
            "runs": result["runs"],
        }

    elif source.platform == "apify" and source.backend == "actor":
        result = run_apify_actor_source(source, resolver)
        filename = "actor_raw.json"

        payload = {
            "source_id": source.id,
            "platform": source.platform,
            "backend": source.backend,
            "link": source.link,
            "credential": source.credential,
            "options": source.options,
            "collected_at": _utc_now_iso(),
            "actor_id": result["actor_id"],
            "input": result["input"],
            "items": result["items"],
        }

    elif source.platform == "twitter" and source.backend == "apify":
        result = run_twitter_apify_source(source, resolver)
        filename = "twitter_raw.json"

        payload = {
            "source_id": source.id,
            "platform": source.platform,
            "backend": source.backend,
            "link": source.link,
            "credential": source.credential,
            "options": source.options,
            "collected_at": _utc_now_iso(),
            "actor_id": result["actor_id"],
            "input": result["input"],
            "items": result["items"],
        }

    else:
        raise ValueError(
            f"Unsupported source platform/backend: "
            f"{source.platform!r}/{source.backend!r}"
        )

    output_path = _raw_source_dir(config, source) / filename
    return write_json(output_path, payload)



def collect_all_raw(
    config: UMUCollectProjectConfig,
    *,
    source_id: str | None = None,
) -> list[Path]:
    paths = []

    for source in select_sources(config, source_id):
        path = collect_source_raw(config, source)
        paths.append(path)

    return paths