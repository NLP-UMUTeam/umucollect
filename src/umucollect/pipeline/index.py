from __future__ import annotations

from pathlib import Path

from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig
from umucollect.io.json import read_jsonl
from umucollect.store import SQLiteItemStore
from umucollect.pipeline.sources import select_sources


def _format_path(template: str, base: str) -> Path:
    return Path(template.format(base=base))


def _database_path(config: UMUCollectProjectConfig) -> Path:
    base = config.paths.base
    return _format_path(config.storage.database.path, base=base)


def _normalized_source_path(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
) -> Path:
    base = config.paths.base
    normalized_root = _format_path(config.storage.normalized.path, base=base)
    return normalized_root / source.id / "items.jsonl"


def index_source(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
) -> int:
    """Index one normalized source into the project SQLite memory."""
    input_path = _normalized_source_path(config, source)

    rows = read_jsonl(input_path)

    store = SQLiteItemStore(_database_path(config))
    store.init()
    return store.upsert_items(rows)


def index_all(
    config: UMUCollectProjectConfig,
    *,
    source_id: str | None = None,
) -> int:
    """Index normalized sources into the project SQLite memory."""
    total = 0

    store = SQLiteItemStore(_database_path(config))
    store.init()

    for source in select_sources(config, source_id):
        input_path = _normalized_source_path(config, source)
        rows = read_jsonl(input_path)
        total += store.upsert_items(rows)

    return total