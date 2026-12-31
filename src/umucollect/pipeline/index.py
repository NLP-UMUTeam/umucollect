"""
`umucollect index`: load normalized runs into the project SQLite database.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from umucollect.config.paths import format_path
from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.io.json import read_jsonl
from umucollect.pipeline.normalize import (
    PLATFORMS,
    RECORD_FILES,
    list_platform_runs,
    normalized_root,
)
from umucollect.pipeline.runs import resolve_run_id
from umucollect.store import SQLiteStore


def index_all(
    config: UMUCollectProjectConfig,
    *,
    platform: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Load normalized runs (the latest per platform by default) into the SQLite tables."""
    store = SQLiteStore(format_path(config.storage.database.path, config))
    store.init()

    results: dict[str, Any] = {}

    for name in (platform,) if platform else PLATFORMS:
        runs = list_platform_runs(config, name)
        if not runs or (run_id is not None and run_id not in runs):
            continue

        platform_run = resolve_run_id(runs, run_id, source_id=name)
        directory = normalized_root(config) / name / platform_run
        statuses: Counter = Counter()

        # Accounts and posts before comments, so comments can be linked to their posts.
        for filename in RECORD_FILES.values():
            for record in read_jsonl(directory / filename):
                statuses[store.upsert(record)] += 1

        results[f"{name}/{platform_run}"] = dict(statuses)

    linked = store.link_comments_to_posts()
    if linked:
        results["comments linked to their post by URL"] = linked

    return results
