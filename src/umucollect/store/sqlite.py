"""
SQLite project database.

Tables:

- accounts, posts, comments: latest version of each normalized record (by id), with the main
  fields as columns for easy queries and the whole record in data_json.
- snapshots: one row per record, run and source, with the values that change over time
  (followers, likes, views...). This is the history across collection runs.
- web_urls: URLs of the websites of `sites:` and their state: pending, downloaded, failed
  (retried in later runs), not_html, other_language, excluded, or listed (found and kept with the
  text of its link, not downloaded: `download: links`; the news of a project, pipeline/news.py,
  picks from them) (connectors/web/crawler.py).
- web_highlights: links of the highlighted boxes of a site (e.g. trending threads), per run.
- media: one row per downloaded file (or failed/skipped download), linked to its owner
  (account, post or comment) and to its path under {base}/media/.

Indexing the same run twice does not count it twice (the stored data is refreshed); indexing an
older run after a newer one does not overwrite the newer data.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RECORD_TABLES: dict[str, dict[str, Any]] = {
    "account": {
        "table": "accounts",
        "columns": [
            "platform",
            "account_id",
            "handle",
            "display_name",
            "followers",
            "following",
            "posts_count",
            "total_likes",
            "total_views",
            "created_at",
        ],
    },
    "post": {
        "table": "posts",
        "columns": [
            "platform",
            "post_id",
            "url",
            "author_id",
            "author_handle",
            "created_at",
            "post_type",
            "title",
            "text_raw",
            "likes",
            "comments",
            "shares",
            "views",
        ],
    },
    "comment": {
        "table": "comments",
        "columns": [
            "platform",
            "comment_id",
            "post_id",
            "post_url",
            "parent_comment_id",
            "depth",
            "author_id",
            "author_handle",
            "created_at",
            "text_raw",
            "likes",
            "replies_count",
        ],
    },
    "page": {
        "table": "pages",
        "columns": [
            "platform",
            "page_id",
            "url",
            "site",
            "section",
            "depth",
            "page_type",
            "title",
            "created_at",
            "lang",
            "http_status",
            "fetched_at",
        ],
    },
}

METRIC_COLUMNS = {"likes", "comments", "shares", "views"}
INTEGER_COLUMNS = METRIC_COLUMNS | {
    "followers",
    "following",
    "posts_count",
    "total_likes",
    "total_views",
    "depth",
    "replies_count",
    "http_status",
}

MEDIA_COLUMNS = [
    "media_id",
    "platform",
    "owner_type",
    "owner_id",
    "role",
    "position",
    "source_url",
    "alt_text",
    "file_path",
    "sha256",
    "size_bytes",
    "mime",
    "run_id",
    "downloaded_at",
    "status",
    "error",
]

OTHER_SCHEMA = [
    """
    CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(platform, post_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS snapshots (
        record_id TEXT NOT NULL,
        record_type TEXT NOT NULL,
        run_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        metrics_json TEXT,
        PRIMARY KEY (record_id, run_id, source_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS media (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        media_id TEXT NOT NULL,
        platform TEXT NOT NULL,
        owner_type TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        role TEXT NOT NULL,
        position INTEGER NOT NULL,
        source_url TEXT,
        alt_text TEXT,
        file_path TEXT,
        sha256 TEXT,
        size_bytes INTEGER,
        mime TEXT,
        run_id TEXT NOT NULL,
        downloaded_at TEXT NOT NULL,
        status TEXT NOT NULL,
        error TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_media_owner ON media(platform, owner_type, owner_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_media_media_id ON media(media_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS web_urls (
        url TEXT PRIMARY KEY,
        site TEXT NOT NULL,
        section TEXT,
        found_at TEXT NOT NULL,
        found_run_id TEXT,
        found_via TEXT,
        depth INTEGER,
        lastmod TEXT,
        status TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        last_attempt_at TEXT,
        downloaded_at TEXT,
        download_run_id TEXT,
        http_status INTEGER,
        error TEXT,
        link_text TEXT,
        title TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_web_urls_site_status ON web_urls(site, status)
    """,
    # Links of the highlighted boxes of a site (`highlights:` in the YAML, e.g. the trending
    # threads of a forum), one row per run in which a link was in a box, with its position.
    """
    CREATE TABLE IF NOT EXISTS web_highlights (
        site TEXT NOT NULL,
        name TEXT NOT NULL,
        url TEXT NOT NULL,
        run_id TEXT NOT NULL,
        rank INTEGER,
        seen_at TEXT NOT NULL,
        found_on TEXT,
        PRIMARY KEY (site, name, url, run_id)
    )
    """,
]

# Columns added to tables of older databases (init adds them if missing): the text of the link
# where a URL was found and the headline a sitemap or feed gives for it.
ADDED_COLUMNS = {"web_urls": {"link_text": "TEXT", "title": "TEXT"}}

# A failed URL is tried again in later runs, up to this number of attempts.
WEB_MAX_ATTEMPTS = 3


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _column_value(record: dict[str, Any], column: str) -> Any:
    if record["record_type"] == "post" and column in METRIC_COLUMNS:
        return (record.get("metrics") or {}).get(column)
    return record.get(column)


def _snapshot(record: dict[str, Any]) -> dict[str, Any]:
    """Values that change over time, stored per run in `snapshots`."""
    if record["record_type"] == "account":
        keys = [
            "followers",
            "following",
            "posts_count",
            "total_likes",
            "total_views",
            "talking_about",
        ]
        return {key: record.get(key) for key in keys}
    if record["record_type"] == "post":
        return record.get("metrics") or {}
    if record["record_type"] == "page":
        return {"modified_at": record.get("modified_at")}
    return {"likes": record.get("likes"), "replies_count": record.get("replies_count")}


class SQLiteStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Websites are collected in parallel threads: wait for a lock instead of failing.
        connection = sqlite3.connect(self.path, timeout=60)
        connection.row_factory = sqlite3.Row
        return connection

    def init(self) -> None:
        with self.connect() as connection:
            for spec in RECORD_TABLES.values():
                columns = ",\n".join(
                    f"{column} {'INTEGER' if column in INTEGER_COLUMNS else 'TEXT'}"
                    for column in spec["columns"]
                )
                connection.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS {spec["table"]} (
                        id TEXT PRIMARY KEY,
                        {columns},
                        first_seen_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        seen_count INTEGER NOT NULL DEFAULT 1,
                        data_json TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{spec['table']}_platform "
                    f"ON {spec['table']}(platform)"
                )

            for statement in OTHER_SCHEMA:
                connection.execute(statement)

            for table, columns in ADDED_COLUMNS.items():
                present = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                for column, kind in columns.items():
                    if column not in present:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    # --- Normalized records ---------------------------------------------------------------

    def upsert(self, record: dict[str, Any]) -> str:
        """Insert or update one record. Returns inserted | updated | older | refreshed.

        Indexing a run that was already indexed (e.g. after fixing a normalizer) refreshes the
        stored data of that run without counting it as a new sighting.
        """
        spec = RECORD_TABLES[record["record_type"]]
        table, columns = spec["table"], spec["columns"]
        collection = record.get("collection") or {}
        run_id = collection.get("run_id") or "unknown"
        source_id = collection.get("source_id") or "unknown"
        seen_at = collection.get("collected_at") or _utc_now_iso()
        data_json = json.dumps(record, ensure_ascii=False, sort_keys=True)
        snapshot_json = json.dumps(_snapshot(record), ensure_ascii=False, sort_keys=True)

        with self.connect() as connection:
            inserted = connection.execute(
                """
                INSERT OR IGNORE INTO snapshots
                    (record_id, record_type, run_id, source_id, observed_at, metrics_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (record["id"], record["record_type"], run_id, source_id, seen_at, snapshot_json),
            ).rowcount

            existing = connection.execute(
                f"SELECT last_seen_at FROM {table} WHERE id = ?", (record["id"],)
            ).fetchone()

            values = [_column_value(record, column) for column in columns]

            if not inserted:
                connection.execute(
                    "UPDATE snapshots SET metrics_json = ? "
                    "WHERE record_id = ? AND run_id = ? AND source_id = ?",
                    (snapshot_json, record["id"], run_id, source_id),
                )
                if existing is not None and seen_at >= existing["last_seen_at"]:
                    assignments = ", ".join(f"{column} = ?" for column in columns)
                    connection.execute(
                        f"UPDATE {table} SET {assignments}, data_json = ? WHERE id = ?",
                        [*values, data_json, record["id"]],
                    )
                return "refreshed"

            if existing is None:
                connection.execute(
                    f"INSERT INTO {table} (id, {', '.join(columns)}, first_seen_at, last_seen_at, "
                    f"seen_count, data_json) VALUES ({', '.join('?' * (len(columns) + 5))})",
                    [record["id"], *values, seen_at, seen_at, 1, data_json],
                )
                return "inserted"

            if seen_at < existing["last_seen_at"]:
                connection.execute(
                    f"UPDATE {table} SET first_seen_at = MIN(first_seen_at, ?), "
                    f"seen_count = seen_count + 1 WHERE id = ?",
                    (seen_at, record["id"]),
                )
                return "older"

            assignments = ", ".join(f"{column} = ?" for column in columns)
            connection.execute(
                f"UPDATE {table} SET {assignments}, last_seen_at = ?, "
                f"seen_count = seen_count + 1, data_json = ? WHERE id = ?",
                [*values, seen_at, data_json, record["id"]],
            )
            return "updated"

    def link_comments_to_posts(self) -> int:
        """Fill post_id of comments that only know their post URL (Instagram, Facebook)."""
        post_by_url = """
            SELECT p.post_id FROM posts p
            WHERE p.platform = comments.platform
              AND rtrim(p.url, '/') = rtrim(comments.post_url, '/')
        """
        with self.connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE comments
                SET post_id = ({post_by_url}),
                    data_json = json_set(data_json, '$.post_id', ({post_by_url}))
                WHERE post_id IS NULL
                  AND post_url IS NOT NULL
                  AND EXISTS ({post_by_url})
                """
            )
            return cursor.rowcount

    # --- Media files ----------------------------------------------------------------------

    def record_media(self, row: dict[str, Any]) -> None:
        """Register a media download attempt.

        A successful download replaces earlier failed or skipped attempts for the same media id;
        a failed or skipped attempt replaces earlier failed or skipped ones. Rows with a file
        (status ok) are never removed.
        """
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM media WHERE media_id = ? AND status != 'ok'",
                (row["media_id"],),
            )
            connection.execute(
                f"INSERT INTO media ({', '.join(MEDIA_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(MEDIA_COLUMNS))})",
                [row.get(column) for column in MEDIA_COLUMNS],
            )

    def has_media_file(self, media_id: str) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM media WHERE media_id = ? AND status = 'ok' LIMIT 1",
                (media_id,),
            ).fetchone()
            return row is not None

    def find_media_file(self, media_id: str, sha256: str) -> str | None:
        """Return the stored file path of this exact content for this media id, if any."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT file_path FROM media "
                "WHERE media_id = ? AND sha256 = ? AND status = 'ok' LIMIT 1",
                (media_id, sha256),
            ).fetchone()
            return None if row is None else row["file_path"]

    # --- Web URLs (crawler of websites, connectors/web/) --------------------------------------

    def web_known_urls(self, site: str) -> set[str]:
        with self.connect() as connection:
            return {
                row["url"]
                for row in connection.execute("SELECT url FROM web_urls WHERE site = ?", (site,))
            }

    def web_add_urls(self, site: str, rows: list[dict[str, Any]], run_id: str) -> int:
        """Register new URLs, pending (or the `status` of the row, e.g. listed); already known
        ones are left as they are. Returns how many were new."""
        now = _utc_now_iso()
        with self.connect() as connection:
            return sum(
                connection.execute(
                    """
                    INSERT OR IGNORE INTO web_urls
                        (url, site, section, found_at, found_run_id, found_via, depth, lastmod,
                         status, link_text, title)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["url"],
                        site,
                        row.get("section"),
                        now,
                        run_id,
                        row.get("found_via"),
                        row.get("depth"),
                        row.get("lastmod"),
                        row.get("status") or "pending",
                        row.get("link_text"),
                        row.get("title"),
                    ),
                ).rowcount
                for row in rows
            )

    def web_promote_continuations(self, site: str, rows: list[dict[str, Any]]) -> None:
        """Queue rediscovered pagination links only if previously listed at a deeper level."""
        if not rows:
            return
        with closing(self.connect()) as connection, connection:
            connection.executemany(
                """
                UPDATE web_urls SET depth = ?, status = 'pending'
                WHERE site = ? AND url = ? AND status = 'listed' AND depth > ?
                """,
                [(row["depth"], site, row["url"], row["depth"]) for row in rows],
            )

    def web_list_deep_pending(self, site: str, max_depth: int) -> int:
        """`download: links`: pending URLs of the last level (registered when every page was
        downloaded) are listed instead, as the new ones. Returns how many."""
        with self.connect() as connection:
            return connection.execute(
                "UPDATE web_urls SET status = 'listed' WHERE site = ? AND status = 'pending' "
                "AND COALESCE(depth, 1) >= ?",
                (site, max_depth),
            ).rowcount

    def web_fill_texts(self, rows: list[dict[str, Any]]) -> None:
        """Text of the link and headline of URLs already known that did not have them yet."""
        rows = [row for row in rows if row.get("link_text") or row.get("title")]
        if not rows:
            return
        with self.connect() as connection:
            connection.executemany(
                """
                UPDATE web_urls SET link_text = COALESCE(link_text, ?), title = COALESCE(title, ?)
                WHERE url = ? AND (link_text IS NULL OR title IS NULL)
                """,
                [(row.get("link_text"), row.get("title"), row["url"]) for row in rows],
            )

    def web_pending_urls(
        self, site: str, limit: int, max_depth: int | None = None
    ) -> list[dict[str, Any]]:
        """URLs to download: pending ones and then failed ones with attempts left; the nearest to
        the start first (depth), then the newest by date (dated ones before undated ones), then
        in the order they were found. With `max_depth`, only those above it (`download: links`:
        the pages whose links are followed)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT url, section, status, attempts, depth, found_via FROM web_urls
                WHERE site = ? AND (status = 'pending' OR (status = 'failed' AND attempts < ?))
                    AND (? IS NULL OR COALESCE(depth, 1) < ?)
                ORDER BY status = 'failed',
                    NOT EXISTS (SELECT 1 FROM web_highlights h
                                WHERE h.site = web_urls.site AND h.url = web_urls.url),
                    COALESCE(depth, 1), lastmod IS NULL, lastmod DESC, found_at, rowid
                LIMIT ?
                """,
                (site, WEB_MAX_ATTEMPTS, max_depth, max_depth, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def web_add_highlights(
        self, site: str, name: str, urls: list[str], run_id: str, found_on: str
    ) -> None:
        """The links of a highlighted box seen in this run, in order (rank 1, 2...)."""
        now = _utc_now_iso()
        with self.connect() as connection:
            connection.executemany(
                """
                INSERT OR IGNORE INTO web_highlights
                    (site, name, url, run_id, rank, seen_at, found_on)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (site, name, url, run_id, rank, now, found_on)
                    for rank, url in enumerate(urls, 1)
                ],
            )

    def web_mark_url(
        self,
        url: str,
        status: str,
        *,
        run_id: str,
        http_status: int | None = None,
        error: str | None = None,
    ) -> None:
        now = _utc_now_iso()
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE web_urls SET status = ?, attempts = attempts + 1, last_attempt_at = ?,
                    downloaded_at = CASE WHEN ? = 'downloaded' THEN ? ELSE downloaded_at END,
                    download_run_id = ?, http_status = ?, error = ?
                WHERE url = ?
                """,
                (status, now, status, now, run_id, http_status, error, url),
            )
