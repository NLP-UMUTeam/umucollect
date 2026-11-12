from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from umucollect.config.paths import format_path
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
    run_id = run_id or new_run_id()

    if source.platform == "web" and source.backend == "crawler":
        # Website (`sites:`): crawl, keeping the state of its URLs in the project database
        # (web_urls) and the HTML of its pages next to the raw file.
        from umucollect.connectors.web.crawler import collect_site
        from umucollect.pipeline.runs import raw_source_dir
        from umucollect.store import SQLiteStore

        store = SQLiteStore(format_path(config.storage.database.path, config))
        store.init()
        # The HTML of every page goes next to the raw file of the run: raw/<source>/<run_id>/.
        html_dir = raw_source_dir(config, source) / run_id
        payload = collect_site(source, store, run_id, html_dir=html_dir)

    elif source.platform == "youtube" and source.backend == "api" and source.connector == "channel":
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

    run_id, output_path = new_raw_run_path(config, source, run_id)

    payload = {
        "source_id": source.id,
        "platform": source.platform,
        "backend": source.backend,
        "link": source.link,
        "credential": source.credential,
        "account": source.account,
        "category": source.category,
        "query": source.query,
        "kind": source.kind,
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

    Websites (`sites:`) are collected at the same time, one thread per site, while the
    social sources run one after the other: each site keeps its own `delay` and robots.txt, so
    no site gets more requests than alone. Results keep the YAML order.
    """
    run_id = run_id or new_run_id()
    collected: dict[str, dict[str, Any]] = {}
    results: dict[str, CollectResult] = {}
    sources = select_sources(config, source_id)
    sites = [source for source in sources if is_site(source)]

    with ThreadPoolExecutor(max_workers=max(1, min(len(sites), MAX_PARALLEL_SITES))) as pool:
        running = {source.id: pool.submit(_collect_one, config, source, run_id) for source in sites}
        _collect_in_order(
            config, [s for s in sources if not is_site(s)], run_id, collected, results
        )
        for source_id_, future in running.items():
            results[source_id_] = future.result()

    return [results[source.id] for source in sources if source.id in results]


# Websites collected at the same time (one thread each).
MAX_PARALLEL_SITES = 8


def is_site(source: SourceConfig) -> bool:
    return source.platform == "web" and source.backend == "crawler"


def _collect_one(config: UMUCollectProjectConfig, source: SourceConfig, run_id: str):
    """One source that does not depend on others; a failure is reported, not raised."""
    try:
        return CollectResult(source.id, path=collect_source_raw(config, source, run_id=run_id))
    except Exception as error:  # noqa: BLE001 - report and go on with the next source
        return CollectResult(source.id, error=f"{type(error).__name__}: {error}"[:1000])


def _collect_in_order(
    config: UMUCollectProjectConfig,
    sources: list[SourceConfig],
    run_id: str,
    collected: dict[str, dict[str, Any]],
    results: dict[str, CollectResult],
) -> None:
    for source in sources:
        try:
            effective = resolve_chained_source(source, collected)
        except ChainError as error:
            results[source.id] = CollectResult(source.id, skipped=str(error))
            continue

        chain = effective.options.get("inputs_from_applied")
        if chain and not effective.options["input"][chain["input_key"]]:
            reason = f"nothing to collect: {chain['source']!r} has no items"
            results[source.id] = CollectResult(source.id, skipped=reason)
            continue

        try:
            path = collect_source_raw(config, effective, run_id=run_id)
        except Exception as error:  # noqa: BLE001 - report and go on with the next source
            message = f"{type(error).__name__}: {error}"[:1000]
            failed_run = getattr(error, "run", None) or None
            results[source.id] = CollectResult(source.id, error=message, failed_run=failed_run)
            continue

        collected[source.id] = read_json(path)
        results[source.id] = CollectResult(source.id, path=path)
