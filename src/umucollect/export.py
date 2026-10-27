"""
`umucollect export`: write data from the project database to CSV or JSON Lines. Read-only.

What to export is described in the `exports:` block of the project YAML:

    exports:
      - id: posts_csv
        format: csv                 # csv | jsonl
        dataset: posts              # accounts | posts | comments | pages | media | snapshots
                                    # | interactions | users
        fields: [platform, author_handle, created_at, text_raw, metrics.likes, metrics.views]
        filters: {platforms: [instagram, tiktok], since: 7d}
        path: "{base}/exports/{id}_{run_id}.csv"

- `fields` are dotted paths into each record (`metrics.likes`, `extra.isPinned`, `media_refs.0`).
- In `comments`, fields can also read what the comment answers, to give context without another
  query: `parent.<field>` (the comment it replies to), `post.<field>` (its post) and
  `context.<field>` (the parent for replies, the post for top-level comments), e.g.
  `context.text_raw`, `post.text_raw`, `parent.author_handle`.
  Without `fields`, JSON Lines gets the whole record and CSV the main columns of the table.
- Records also carry `first_seen_at`, `last_seen_at` and `seen_count` from the database.
- In CSV, lists and dicts are written as JSON and missing values as empty cells (0 stays 0).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from umucollect.config.schema import ExportConfig, ExportFilters, UMUCollectProjectConfig
from umucollect.exporters import write_csv, write_jsonl
from umucollect.interactions import (
    INTERACTION_FIELDS,
    USER_FIELDS,
    interactions,
    user_key,
    users,
)
from umucollect.stats import parse_since
from umucollect.store.sqlite import MEDIA_COLUMNS, METRIC_COLUMNS, RECORD_TABLES

RECORD_DATASETS = {spec["table"]: record_type for record_type, spec in RECORD_TABLES.items()}
SEEN_COLUMNS = ["first_seen_at", "last_seen_at", "seen_count"]
SNAPSHOT_COLUMNS = ["record_id", "record_type", "run_id", "source_id", "observed_at", "metrics"]

# Column used by each filter, per dataset; None means the filter does not apply to it.
SINCE_COLUMN = {"media": "downloaded_at", "snapshots": "observed_at"}
HANDLE_COLUMN = {
    "accounts": "handle",
    "posts": "author_handle",
    "comments": "author_handle",
    "pages": "site",
}
SNAPSHOT_PLATFORM = "substr(record_id, 1, instr(record_id, ':') - 1)"


class ExportError(ValueError):
    """An export cannot be done as configured."""


@dataclass
class ExportResult:
    export_id: str
    path: Path
    rows: int


def resolve(record: dict[str, Any], path: str) -> Any:
    """Value at a dotted path (`metrics.likes`, `media_refs.0`); None if any part is missing."""
    value: Any = record
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


CONTEXT_PREFIXES = ("parent.", "post.", "context.")


def _records_by_id(connection: sqlite3.Connection, table: str, ids: set[str]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    ids_list = sorted(ids)
    for start in range(0, len(ids_list), 500):
        chunk = ids_list[start : start + 500]
        query = f"SELECT id, data_json FROM {table} WHERE id IN ({', '.join('?' * len(chunk))})"
        for row in connection.execute(query, chunk):
            found[row["id"]] = json.loads(row["data_json"])
    return found


def attach_context(connection: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    """Add `parent`, `post` and `context` (the parent, or the post at depth 0) to comment rows."""
    parent_ids = {
        f"{row['platform']}:comment:{row['parent_comment_id']}"
        for row in rows
        if row.get("parent_comment_id")
    }
    post_ids = {f"{row['platform']}:post:{row['post_id']}" for row in rows if row.get("post_id")}
    parents = _records_by_id(connection, "comments", parent_ids)
    posts = _records_by_id(connection, "posts", post_ids)
    for row in rows:
        parent = parents.get(f"{row['platform']}:comment:{row.get('parent_comment_id')}")
        post = posts.get(f"{row['platform']}:post:{row.get('post_id')}")
        row["parent"], row["post"] = parent, post
        row["context"] = parent if row.get("parent_comment_id") else post


def default_fields(dataset: str) -> list[str]:
    """Main columns of a dataset, used for CSV when the export has no `fields`."""
    if dataset == "interactions":
        return list(INTERACTION_FIELDS)
    if dataset == "users":
        return list(USER_FIELDS)
    if dataset in RECORD_DATASETS:
        record_type = RECORD_DATASETS[dataset]
        columns = [
            f"metrics.{column}" if record_type == "post" and column in METRIC_COLUMNS else column
            for column in RECORD_TABLES[record_type]["columns"]
        ]
        return ["id", *columns, *SEEN_COLUMNS]
    if dataset == "media":
        return ["id", *MEDIA_COLUMNS]
    return list(SNAPSHOT_COLUMNS)


def _where(dataset: str, filters: ExportFilters) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if filters.platforms:
        column = SNAPSHOT_PLATFORM if dataset == "snapshots" else "platform"
        clauses.append(f"{column} IN ({', '.join('?' * len(filters.platforms))})")
        params.extend(filters.platforms)

    if filters.since:
        column = SINCE_COLUMN.get(dataset, "first_seen_at")
        clauses.append(f"{column} >= ?")
        params.append(parse_since(filters.since).isoformat())

    if filters.published_since:
        if dataset not in ("posts", "comments", "pages"):
            raise ExportError("filters.published_since only applies to posts, comments and pages")
        clauses.append("created_at >= ?")
        params.append(parse_since(filters.published_since).isoformat())

    if filters.accounts:
        column = HANDLE_COLUMN.get(dataset)
        if column is None:
            raise ExportError(
                "filters.accounts only applies to accounts, posts, comments and pages (site)"
            )
        handles = [handle.lower().lstrip("@") for handle in filters.accounts]
        clauses.append(f"lower(ltrim({column}, '@')) IN ({', '.join('?' * len(handles))})")
        params.extend(handles)

    return clauses, params


def graph_rows(
    connection: sqlite3.Connection, dataset: str, filters: ExportFilters
) -> list[dict[str, Any]]:
    """`interactions` or `users`, from the posts and comments that pass the filters."""
    if filters.accounts:
        raise ExportError("filters.accounts does not apply to interactions and users")
    posts = load_rows(connection, "posts", filters)
    comments = load_rows(connection, "comments", filters)
    all_posts = load_rows(connection, "posts", ExportFilters(platforms=filters.platforms))
    edges = interactions(posts, comments, all_posts=all_posts)
    if dataset == "interactions":
        return edges
    profiles = load_rows(connection, "accounts", ExportFilters(platforms=filters.platforms))
    project = {
        (row["platform"], user_key(row.get("handle") or row.get("display_name")))
        for row in profiles
    }
    return users(posts, comments, edges, project_accounts=project)


def load_rows(
    connection: sqlite3.Connection, dataset: str, filters: ExportFilters
) -> list[dict[str, Any]]:
    """Rows of a dataset that pass the filters, as dicts (whole records for accounts/posts/
    comments, table rows for media and snapshots, computed rows for interactions and users)."""
    if dataset in ("interactions", "users"):
        return graph_rows(connection, dataset, filters)
    clauses, params = _where(dataset, filters)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    if dataset in RECORD_DATASETS:
        order = "platform, created_at, id"
        query = (
            f"SELECT data_json, {', '.join(SEEN_COLUMNS)} FROM {dataset} {where} ORDER BY {order}"
        )
        rows = []
        for row in connection.execute(query, params):
            record = json.loads(row["data_json"])
            record.update({column: row[column] for column in SEEN_COLUMNS})
            rows.append(record)
        return rows

    order = (
        "platform, owner_type, owner_id, role, position" if dataset == "media" else "observed_at"
    )
    rows = [
        dict(row)
        for row in connection.execute(f"SELECT * FROM {dataset} {where} ORDER BY {order}", params)
    ]

    if dataset == "snapshots":
        for row in rows:
            row["metrics"] = json.loads(row.pop("metrics_json") or "null")

    return rows


def _output_path(config: UMUCollectProjectConfig, export: ExportConfig, run_id: str) -> Path:
    template = export.path or "{base}/exports/{id}_{run_id}." + export.format
    return Path(
        template.format(
            base=config.paths.base,
            id=export.id,
            run_id=run_id,
            date=datetime.now(UTC).strftime("%Y%m%d"),
        )
    )


def _connect(config: UMUCollectProjectConfig) -> sqlite3.Connection:
    path = Path(config.storage.database.path.format(base=config.paths.base))
    if not path.exists():
        raise ExportError(f"No database at {path}: run collect, normalize and index first")
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def run_export(
    config: UMUCollectProjectConfig,
    export: ExportConfig,
    *,
    run_id: str,
    connection: sqlite3.Connection | None = None,
) -> ExportResult:
    """Write one export and return where and how many rows."""
    if export.format not in ("csv", "jsonl"):
        raise ExportError(f"Export {export.id!r}: format {export.format!r} is not supported yet")

    own_connection = connection is None
    connection = connection or _connect(config)
    try:
        rows = load_rows(connection, export.dataset, export.filters)
        if any(field.startswith(CONTEXT_PREFIXES) for field in export.fields or []):
            if export.dataset != "comments":
                raise ExportError("parent.*, post.* and context.* fields only apply to comments")
            attach_context(connection, rows)
    finally:
        if own_connection:
            connection.close()

    path = _output_path(config, export, run_id)

    if export.format == "csv":
        fields = export.fields or default_fields(export.dataset)
        write_csv(path, [{field: resolve(row, field) for field in fields} for row in rows], fields)
    elif export.fields:
        write_jsonl(path, [{field: resolve(row, field) for field in export.fields} for row in rows])
    else:
        write_jsonl(path, rows)

    return ExportResult(export.id, path, len(rows))


def run_exports(
    config: UMUCollectProjectConfig,
    *,
    run_id: str,
    export_id: str | None = None,
) -> list[ExportResult]:
    """Run the exports of the project YAML (all, or the one with `export_id`)."""
    exports = [export for export in config.exports if export_id in (None, export.id)]
    if export_id is not None and not exports:
        available = ", ".join(export.id for export in config.exports) or "none"
        raise ExportError(f"Unknown export {export_id!r}. Exports in the YAML: {available}")

    connection = _connect(config)
    try:
        return [
            run_export(config, export, run_id=run_id, connection=connection) for export in exports
        ]
    finally:
        connection.close()
