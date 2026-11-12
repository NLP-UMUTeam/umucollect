"""
`umucollect normalize`: raw runs -> common records (accounts, posts, comments; pages of the
websites of `sites:`, in normalized/web/).

Output is organized the same way for every platform, whatever number of sources (Actor calls)
it needs; only files with records are written:

    {normalized}/<platform>/<run_id>/accounts.jsonl
    {normalized}/<platform>/<run_id>/posts.jsonl
    {normalized}/<platform>/<run_id>/comments.jsonl

Every record keeps the source it comes from in `collection.source_id`. The raw data stays per
source in {raw}/<source_id>/<run_id>.json. Which fields are written is set by the `normalization:`
block of the YAML (profile minimal / standard / full and per-type include / exclude); see
umucollect/normalize/fields.py.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from umucollect.config.paths import format_path
from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig
from umucollect.io.json import read_json, write_jsonl
from umucollect.media import extract_media_refs
from umucollect.normalize import UnsupportedPayload, normalize_payload
from umucollect.normalize.fields import apply_field_policy
from umucollect.normalize.thread import set_thread
from umucollect.pipeline.runs import list_raw_runs, raw_run_path, resolve_run_id

PLATFORMS = ("instagram", "twitter", "tiktok", "facebook", "youtube", "web")

RECORD_FILES = {
    "account": "accounts.jsonl",
    "post": "posts.jsonl",
    "comment": "comments.jsonl",
    "page": "pages.jsonl",
}


def normalized_root(config: UMUCollectProjectConfig) -> Path:
    return format_path(config.storage.normalized.path, config)


def list_platform_runs(config: UMUCollectProjectConfig, platform: str) -> list[str]:
    directory = normalized_root(config) / platform
    if not directory.exists():
        return []

    return sorted(
        path.name
        for path in directory.iterdir()
        if path.is_dir() and any((path / name).exists() for name in RECORD_FILES.values())
    )


def _merge(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Combine two versions of the same record: values of `new` win unless they are null.

    E.g. an Instagram comment seen inside its post (has post_id) and from the comments Actor
    (has the comment URL): the merged record has both.
    """
    merged = dict(old)
    for key, value in new.items():
        if value is not None or key not in merged:
            merged[key] = value
    return merged


def _deduplicate(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One record per id (YouTube replies embedded and fetched apart, the author of every tweet,
    Instagram comments from two Actors...)."""
    unique: dict[str, dict[str, Any]] = {}
    for record in records:
        unique[record["id"]] = (
            _merge(unique[record["id"]], record) if record["id"] in unique else record
        )
    return list(unique.values())


def _attach_media_refs(records: list[dict[str, Any]], payload: dict[str, Any]) -> None:
    """Link accounts and posts to their files in the `media` table (same media ids)."""
    by_owner: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for ref in extract_media_refs(payload):
        by_owner[(ref.platform, ref.owner_type, str(ref.owner_id))].append(ref.media_id)

    for record in records:
        if record["record_type"] == "account":
            native_id = record.get("account_id")
        elif record["record_type"] == "post":
            native_id = record.get("post_id")
        elif record["record_type"] == "page":
            native_id = record.get("page_id")
        elif record["record_type"] == "comment":
            native_id = record.get("comment_id")
        else:
            continue
        if native_id is not None:
            record["media_refs"] = by_owner.get(
                (record["platform"], record["record_type"], str(native_id)), []
            )


def raw_only_sources(config: UMUCollectProjectConfig) -> list[SourceConfig]:
    """Sources that have raw data but are not in the YAML any more (renamed, or of a platform in
    `disabled_platforms`), rebuilt from their raw files so they can be normalized again."""
    known = {source.id for source in config.sources}
    root = format_path(config.storage.raw.path, config)
    sources = []
    for folder in sorted(path for path in root.iterdir() if path.is_dir()) if root.is_dir() else []:
        if folder.name in known:
            continue
        files = sorted(folder.glob("*.json"))
        if not files:
            continue
        payload = read_json(files[-1])
        sources.append(
            SourceConfig(
                id=folder.name,
                platform=payload.get("platform") or "unknown",
                backend=payload.get("backend"),
                account=payload.get("account"),
                category=payload.get("category"),
                query=payload.get("query"),
            )
        )
    return sources


def normalize_all(
    config: UMUCollectProjectConfig,
    *,
    run_id: str | None = None,
    all_sources: bool = False,
) -> dict[str, Any]:
    """Normalize the latest raw run of every source (or the given run) and write one folder per
    platform and run. Returns counts per platform/run, plus sources that could not be read.

    With `all_sources`, also the raw data of sources that are no longer in the YAML (renamed, or
    of a disabled platform), e.g. to normalize everything again after a change of code."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    problems: dict[str, str] = {}
    sources = [*config.sources, *(raw_only_sources(config) if all_sources else [])]

    for source in sources:
        runs = list_raw_runs(config, source)
        if not runs or (run_id is not None and run_id not in runs):
            continue

        source_run = resolve_run_id(runs, run_id, source_id=source.id)
        raw_path = raw_run_path(config, source, source_run)
        payload = read_json(raw_path)
        payload["raw_dir"] = str(raw_path.parent)  # web pages: their HTML is in raw_dir/<run>/
        if source.kind == "web" and source.options:
            # What is taken out of the saved HTML follows the YAML of now (`extract:`), not the
            # one of the day it was downloaded.
            payload["options"] = source.options

        try:
            records = normalize_payload(payload)
        except UnsupportedPayload as error:
            problems[source.id] = str(error)
            continue

        _attach_media_refs(records, payload)

        collection = {
            "source_id": source.id,
            "run_id": source_run,
            "collected_at": payload.get("collected_at"),
            "actor_id": payload.get("actor_id"),
            "connector": payload.get("connector"),
            # Account and category of the source (`accounts:` in the YAML); older raw files
            # do not have them, so the current YAML is used.
            "account": payload.get("account", source.account),
            "category": payload.get("category", source.category),
            "query": payload.get("query", source.query),
            # Super-category: social (networks) or web (websites); older raw files are social.
            "kind": payload.get("kind") or source.kind,
        }

        for record in records:
            record["collection"] = collection
            groups[(record["platform"], source_run)].append(record)

    results: dict[str, Any] = {}

    for (platform, source_run), records in sorted(groups.items()):
        records = _deduplicate(records)
        set_thread(
            [record for record in records if record["record_type"] == "comment"],
            [record for record in records if record["record_type"] == "post"],
        )
        # Keep only the fields the YAML asks for (normalization.profile / fields).
        records = [apply_field_policy(record, config.normalization) for record in records]

        output_dir = normalized_root(config) / platform / source_run
        counts = {}

        for record_type, filename in RECORD_FILES.items():
            typed = [record for record in records if record["record_type"] == record_type]
            path = output_dir / filename
            if typed:
                write_jsonl(path, typed)
            elif path.exists():
                path.unlink()  # derived file from a previous normalization of this run
            # Pages are counted only for websites, the other types only for networks.
            if typed or (record_type == "page") == (platform == "web"):
                counts[record_type] = len(typed)

        results[f"{platform}/{source_run}"] = counts

    if problems:
        results["not normalized"] = problems

    return results
