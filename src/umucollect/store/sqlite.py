from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class SQLiteItemStore:
    """SQLite-backed item memory for UMUCollect projects.

    Items are deduplicated by their normalized `id`.
    Repeated sightings update `last_seen_at` and increment `seen_count`.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def init(self) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    type TEXT,
                    provider_id TEXT,
                    url TEXT,
                    title TEXT,
                    description TEXT,
                    published_at TEXT,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    seen_count INTEGER NOT NULL DEFAULT 1,
                    data_json TEXT NOT NULL
                )
                """
            )

            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_items_platform
                ON items(platform)
                """
            )

            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_items_source_id
                ON items(source_id)
                """
            )

            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_items_published_at
                ON items(published_at)
                """
            )

    def upsert_item(
        self,
        item: dict[str, Any],
        *,
        seen_at: str | None = None,
    ) -> None:
        item_id = item["id"]
        now = seen_at or _utc_now_iso()

        data_json = json.dumps(item, ensure_ascii=False, sort_keys=True)

        with self.connect() as connection:
            existing = connection.execute(
                "SELECT id FROM items WHERE id = ?",
                (item_id,),
            ).fetchone()

            if existing is None:
                connection.execute(
                    """
                    INSERT INTO items (
                        id,
                        platform,
                        source_id,
                        type,
                        provider_id,
                        url,
                        title,
                        description,
                        published_at,
                        first_seen_at,
                        last_seen_at,
                        seen_count,
                        data_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_id,
                        item.get("platform"),
                        item.get("source_id"),
                        item.get("type"),
                        item.get("provider_id"),
                        item.get("url"),
                        item.get("title"),
                        item.get("description"),
                        item.get("published_at"),
                        now,
                        now,
                        1,
                        data_json,
                    ),
                )
            else:
                connection.execute(
                    """
                    UPDATE items
                    SET
                        platform = ?,
                        source_id = ?,
                        type = ?,
                        provider_id = ?,
                        url = ?,
                        title = ?,
                        description = ?,
                        published_at = ?,
                        last_seen_at = ?,
                        seen_count = seen_count + 1,
                        data_json = ?
                    WHERE id = ?
                    """,
                    (
                        item.get("platform"),
                        item.get("source_id"),
                        item.get("type"),
                        item.get("provider_id"),
                        item.get("url"),
                        item.get("title"),
                        item.get("description"),
                        item.get("published_at"),
                        now,
                        data_json,
                        item_id,
                    ),
                )

    def upsert_items(
        self,
        items: list[dict[str, Any]],
        *,
        seen_at: str | None = None,
    ) -> int:
        for item in items:
            self.upsert_item(item, seen_at=seen_at)

        return len(items)

    def count_items(self) -> int:
        with self.connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS count FROM items").fetchone()
            return int(row["count"])

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT data_json FROM items WHERE id = ?",
                (item_id,),
            ).fetchone()

        if row is None:
            return None

        return json.loads(row["data_json"])

    def get_seen_count(self, item_id: str) -> int | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT seen_count FROM items WHERE id = ?",
                (item_id,),
            ).fetchone()

        if row is None:
            return None

        return int(row["seen_count"])


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()