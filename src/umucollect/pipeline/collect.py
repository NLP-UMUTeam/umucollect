from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from rich import progress

from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig
from umucollect.connectors.apify import (
    run_apify_actor_source,
    run_instagram_apify_source,
    run_twitter_apify_source,
)
from umucollect.connectors.youtube import (
    run_youtube_channel_source,
    run_youtube_search_source,
)
from umucollect.connectors.youtube.search import search_details
from umucollect.credentials import CredentialResolver
from umucollect.io.json import read_json, write_json
from umucollect.normalize.common import to_utc
from umucollect.pipeline.runs import new_raw_run_path, new_run_id
from umucollect.pipeline.sources import select_sources
from umucollect.progress import progress


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def collect_source_raw(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
    *,
    run_id: str | None = None,
) -> Path:
    """Collect one source and persist raw connector output as a new per-run JSON file."""
    resolver = CredentialResolver(config.credentials)

    if source.platform == "youtube" and source.backend == "api" and source.connector == "channel":
        payload: dict[str, Any] = run_youtube_channel_source(source, resolver)

    elif source.platform == "youtube" and source.backend == "api":
        responses = run_youtube_search_source(source, resolver)

        payload = {
            "connector": "youtube/search",
            "responses": responses,
        }
        if source.options.get("details"):
            payload.update(search_details(source, resolver, responses))

    elif source.platform == "instagram" and source.backend == "apify":
        result = run_instagram_apify_source(source, resolver)

        payload = {
            "actor_id": result["actor_id"],
            "runs": result["runs"],
        }

    elif source.platform == "apify" and source.backend == "actor":
        result = run_apify_actor_source(source, resolver)

        payload = {
            "actor_id": result["actor_id"],
            "input": result["input"],
            "items": result["items"],
            "linked_datasets": result["linked_datasets"],
            "apify_run": result.get("apify_run"),
        }

    elif source.platform == "twitter" and source.backend == "apify":
        result = run_twitter_apify_source(source, resolver)

        payload = {
            "actor_id": result["actor_id"],
            "input": result["input"],
            "items": result["items"],
            "apify_run": result.get("apify_run"),
        }

    else:
        raise ValueError(
            f"Unsupported source platform/backend: {source.platform!r}/{source.backend!r}"
        )

    run_id, output_path = new_raw_run_path(config, source, run_id or new_run_id())

    payload = {
        "source_id": source.id,
        "platform": source.platform,
        "backend": source.backend,
        "link": source.link,
        "credential": source.credential,
        "account": source.account,
        "category": source.category,
        "query": source.query,
        "options": source.options,
        "run_id": run_id,
        "collected_at": _utc_now_iso(),
        **payload,
    }

    return write_json(output_path, payload)


class ChainError(RuntimeError):
    """A chained source cannot get its inputs from the source it depends on."""


@dataclass
class CollectResult:
    source_id: str
    path: Path | None = None
    error: str | None = None
    skipped: str | None = None
    # Apify run metadata of a failed source (a failed run also costs money).
    failed_run: dict[str, Any] | None = None


def payload_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Main items of a raw payload: Apify items (Instagram `runs` or generic `items`), videos of
    a YouTube channel, or results of a YouTube search."""
    if "runs" in payload:
        return [item for run in payload.get("runs") or [] for item in run.get("items") or []]
    if "video_pages" in payload:
        return [video for page in payload["video_pages"] for video in page.get("items") or []]
    if "responses" in payload:
        return [
            item
            for entry in payload["responses"]
            for item in (entry.get("response") or {}).get("items") or []
        ]
    return list(payload.get("items") or [])


def uses_apify(source: SourceConfig) -> bool:
    """Whether a source is collected through Apify (and so has a cost per result)."""
    return source.backend in ("apify", "actor")


def resolve_chained_source(
    source: SourceConfig,
    collected: dict[str, dict[str, Any]],
) -> SourceConfig:
    """Fill the Actor input of a source from the items of another source of the same run.

    In the YAML:

        options:
          inputs_from:
            source: bbk_instagram_posts   # source collected earlier in the same run
            field: url                    # field of each item to take
            input_key: directUrls         # Actor input field to fill
            as_object: url                # optional: wrap each value as {"url": value}
            since_days: 2                 # optional: only items of the last N days
            date_field: timestamp         # optional: item field with the date (default timestamp)

    The effective input is stored in the raw payload (`options`), so the provenance is kept.
    """
    chain = source.options.get("inputs_from")
    if not chain:
        return source

    origin = collected.get(chain["source"])
    if origin is None:
        raise ChainError(
            f"source {source.id!r} needs {chain['source']!r} collected earlier in the same run "
            f"(put it before in the YAML and check that it did not fail)"
        )

    cutoff = None
    if chain.get("since_days"):
        cutoff = datetime.now(UTC) - timedelta(days=int(chain["since_days"]))

    values: list[Any] = []
    for item in payload_items(origin):
        if cutoff is not None:
            published = to_utc(item.get(chain.get("date_field", "timestamp")))
            if published is None or datetime.fromisoformat(published) < cutoff:
                continue
        value = item.get(chain["field"])
        if value is not None and value not in values and not item.get("error"):
            values.append(value)

    if chain.get("as_object"):
        values = [{chain["as_object"]: value} for value in values]

    options = copy.deepcopy(source.options)
    options.pop("inputs_from")
    options["inputs_from_applied"] = chain
    options["input"] = {**(options.get("input") or {}), chain["input_key"]: values}

    return source.model_copy(update={"options": options})


def apify_runs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Apify run metadata (id, Actor build, cost...) stored in a raw payload, in both layouts.

    Empty for sources that do not use Apify (YouTube API) and for raw files collected before the
    run metadata was recorded.
    """
    runs = [run.get("apify_run") for run in payload.get("runs") or []]
    runs.append(payload.get("apify_run"))
    return [run for run in runs if run]


def collect_all_raw(
    config: UMUCollectProjectConfig,
    *,
    source_id: str | None = None,
    run_id: str | None = None,
) -> list[CollectResult]:
    """Collect all (or one) sources. All sources in one call share the same run id.

    Sources run in YAML order; a source with `inputs_from` uses the items of a source collected
    before it in this run. A failing source is reported and the others go on.
    """
    run_id = run_id or new_run_id()
    collected: dict[str, dict[str, Any]] = {}
    results: list[CollectResult] = []
    sources = list(select_sources(config, source_id))

    for source in progress(
        sources,
        desc="collect",
        unit="source",
        total=len(sources),
    ):
        try:
            effective = resolve_chained_source(source, collected)
        except ChainError as error:
            results.append(CollectResult(source.id, skipped=str(error)))
            continue

        chain = effective.options.get("inputs_from_applied")
        if chain and not effective.options["input"][chain["input_key"]]:
            reason = f"nothing to collect: {chain['source']!r} has no items"
            results.append(CollectResult(source.id, skipped=reason))
            continue

        try:
            path = collect_source_raw(config, effective, run_id=run_id)
        except Exception as error:  # noqa: BLE001 - report and go on with the next source
            message = f"{type(error).__name__}: {error}"[:1000]
            failed_run = getattr(error, "run", None) or None
            results.append(CollectResult(source.id, error=message, failed_run=failed_run))
            continue

        collected[source.id] = read_json(path)
        results.append(CollectResult(source.id, path=path))

    return results
