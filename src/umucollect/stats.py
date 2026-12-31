"""
`umucollect stats`: summary of what a project has collected. Read-only.

Sources of information:

- the project database (`accounts`, `posts`, `comments`, `snapshots`, `media`): counts, what is
  new, coverage of comments and media, evolution over time and top content;
- the raw files (`raw/<source_id>/<run_id>.json`): number of collection runs and Apify cost
  (`apify_run.usageTotalUsd`, recorded since the Apify client runs Actors asynchronously);
- the manifests (`manifests/<run_id>.json`): the last run, its duration and its problems;
- for websites (`sites:`): the state of every URL (`web_urls`), the downloaded pages (`pages`)
  and the last raw index of every site (pages and seconds of its last run).

The main table follows the statistics page of the team's news crawler: one row per platform
(or source, or account) with totals, what is new since a date, success rates and last dates,
plus a totals row.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from umucollect.config.paths import format_path, manifests_dir
from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.io.json import read_json
from umucollect.pipeline.collect import apify_runs, uses_apify
from umucollect.pipeline.runs import list_raw_runs, raw_run_path

ENGAGEMENT_METRICS = ("likes", "comments", "shares")
SECTIONS_SHOWN = 10  # sections of each website in the statistics (the most frequent)
# A page "has text" with at least this many characters (shorter ones are usually a menu, a notice
# or a page built with JavaScript that did not run).
MIN_TEXT_CHARS = 200


def parse_since(value: str | None, *, now: datetime | None = None) -> datetime:
    """`yesterday` (default, last 24 h), `today` (since 00:00 UTC), `7d`, or an ISO date."""
    now = now or datetime.now(UTC)

    if value in (None, "", "yesterday"):
        return now - timedelta(days=1)
    if value == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if value.endswith("d") and value[:-1].isdigit():
        return now - timedelta(days=int(value[:-1]))

    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _database_path(config: UMUCollectProjectConfig) -> Path:
    return format_path(config.storage.database.path, config)


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _pct(part: int | None, total: int | None) -> float | None:
    if not total or part is None:
        return None
    return round(100 * part / total, 1)


def _where(platforms: list[str] | None, alias: str = "") -> tuple[str, list[str]]:
    if not platforms:
        return "1 = 1", []
    prefix = f"{alias}." if alias else ""
    return f"{prefix}platform IN ({', '.join('?' * len(platforms))})", list(platforms)


# --- Cost from raw files -----------------------------------------------------------------


def source_costs(config: UMUCollectProjectConfig) -> dict[str, dict[str, Any]]:
    """Per source: number of collection runs, last run, and Apify cost (total and per day)."""
    costs: dict[str, dict[str, Any]] = {}

    # Also sources no longer in the YAML (a platform in disabled_platforms, or renamed): their
    # runs and cost still count.
    from umucollect.pipeline.normalize import raw_only_sources

    for source in [*config.sources, *raw_only_sources(config)]:
        runs = list_raw_runs(config, source)
        info: dict[str, Any] = {
            "inputs_from": (source.options.get("inputs_from") or {}).get("source"),
            "runs": len(runs),
            "last_run": runs[-1] if runs else None,
            "cost_usd": None,
            "cost_unknown_runs": 0,
            "cost_by_day": {},
        }

        for run_id in runs:
            payload = read_json(raw_run_path(config, source, run_id))
            known = [
                r["usageTotalUsd"]
                for r in apify_runs(payload)
                if r.get("usageTotalUsd") is not None
            ]

            if not uses_apify(source):
                cost = 0.0  # e.g. the official YouTube API: no cost per result
            elif known:
                cost = sum(known)
            else:
                info["cost_unknown_runs"] += 1
                continue

            day = (payload.get("collected_at") or "")[:10] or "unknown"
            info["cost_usd"] = round((info["cost_usd"] or 0) + cost, 6)
            info["cost_by_day"][day] = round(info["cost_by_day"].get(day, 0) + cost, 6)

        costs[source.id] = info

    return costs


def _source_platforms(connection: sqlite3.Connection) -> dict[str, str]:
    """Platform of each source, from the records it produced."""
    rows = connection.execute(
        """
        SELECT DISTINCT json_extract(data_json, '$.collection.source_id') AS source_id, platform
        FROM (SELECT data_json, platform FROM accounts
              UNION ALL SELECT data_json, platform FROM posts
              UNION ALL SELECT data_json, platform FROM comments)
        """
    ).fetchall()
    return {row["source_id"]: row["platform"] for row in rows if row["source_id"]}


# --- Main table ----------------------------------------------------------------------------


def _group_key(by: str) -> dict[str, str]:
    """SQL expressions to group accounts/posts/comments/media by platform, source or account."""
    source = "json_extract(data_json, '$.collection.source_id')"
    if by == "platform":
        return {"accounts": "platform", "posts": "platform", "comments": "platform"}
    if by == "source":
        return {"accounts": source, "posts": source, "comments": source}
    if by == "account":
        return {
            "accounts": "platform || ':' || handle",
            "posts": "platform || ':' || author_handle",
            "comments": (
                "platform || ':' || (SELECT p.author_handle FROM posts p "
                "WHERE p.platform = comments.platform AND p.post_id = comments.post_id)"
            ),
        }
    raise ValueError(f"Unknown grouping {by!r}: use platform, source or account")


def summary_rows(
    connection: sqlite3.Connection,
    *,
    by: str,
    since: datetime,
    platforms: list[str] | None,
    costs: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    keys = _group_key(by)
    where, params = _where(platforms)
    since_iso = since.isoformat()
    rows: dict[str, dict[str, Any]] = defaultdict(dict)

    for table in ("accounts", "posts", "comments"):
        extra = ""
        if table == "posts":
            extra = ", SUM(comments) AS declared"
        for row in connection.execute(
            f"""
            SELECT {keys[table]} AS key, COUNT(*) AS total,
                   SUM(first_seen_at >= ?) AS new, MAX(last_seen_at) AS last_seen {extra}
            FROM {table} WHERE {where} GROUP BY key
            """,
            [since_iso, *params],
        ):
            entry = rows[row["key"] or "?"]
            entry[table] = row["total"]
            entry[f"{table}_new"] = row["new"] or 0
            entry["last_collected_at"] = max(
                filter(None, [entry.get("last_collected_at"), row["last_seen"]]), default=None
            )
            if table == "posts":
                entry["comments_declared"] = row["declared"]

    if by == "platform":
        media_where, media_params = _where(platforms)
        for row in connection.execute(
            f"""
            SELECT platform AS key,
                   SUM(status = 'ok') AS ok, SUM(status = 'failed') AS failed,
                   SUM(status = 'skipped') AS skipped, SUM(CASE WHEN status = 'ok'
                   THEN size_bytes ELSE 0 END) AS bytes
            FROM media WHERE {media_where} GROUP BY platform
            """,
            media_params,
        ):
            rows[row["key"]].update(
                files_ok=row["ok"] or 0,
                files_failed=row["failed"] or 0,
                files_skipped=row["skipped"] or 0,
                files_mb=round((row["bytes"] or 0) / 1024 / 1024, 1),
            )

    if costs is not None and by in ("platform", "source"):
        source_platform = _source_platforms(connection)
        # A chained source with no records yet (e.g. comments of posts that have none) belongs
        # to the platform of the source it takes its input from.
        for source_id, info in costs.items():
            origin = info.get("inputs_from")
            if source_id not in source_platform and origin in source_platform:
                source_platform[source_id] = source_platform[origin]
        for source_id, info in costs.items():
            key = source_id if by == "source" else source_platform.get(source_id)
            # A source with no records still has runs and cost (e.g. an Actor start that found
            # nothing): by source it gets its own row; by platform, only known platforms.
            if key is None or not info["runs"] or (by == "platform" and key not in rows):
                continue
            entry = rows[key]
            entry["runs"] = max(entry.get("runs", 0), info["runs"])
            entry["cost_unknown_runs"] = (
                entry.get("cost_unknown_runs", 0) + info["cost_unknown_runs"]
            )
            if info["cost_usd"] is not None:
                entry["cost_usd"] = round(entry.get("cost_usd", 0) + info["cost_usd"], 6)

    result = []
    for key, entry in sorted(rows.items()):
        entry = {by: key, **entry}
        for table in ("accounts", "posts", "comments"):
            # A group with no rows in a table has 0 of them (a real zero, not unknown).
            entry.setdefault(table, 0)
            entry.setdefault(f"{table}_new", 0)
        entry["comments_pct"] = _pct(entry.get("comments"), entry.get("comments_declared"))
        files_total = sum(entry.get(k, 0) for k in ("files_ok", "files_failed"))
        if files_total:
            entry["files_pct"] = _pct(entry.get("files_ok"), files_total)
        result.append(entry)

    return result


def totals_row(rows: list[dict[str, Any]], by: str) -> dict[str, Any]:
    total: dict[str, Any] = {by: "TOTAL"}
    for row in rows:
        for key, value in row.items():
            if key in (by, "last_collected_at", "comments_pct", "files_pct"):
                continue
            if key == "runs" and isinstance(value, int):
                # Sources are collected together: the number of runs is the max, not the sum.
                total["runs"] = max(total.get("runs", 0), value)
            elif isinstance(value, (int, float)):
                total[key] = round(total.get(key, 0) + value, 6)
    total["last_collected_at"] = max(
        (row["last_collected_at"] for row in rows if row.get("last_collected_at")), default=None
    )
    # Only rows whose platform declares a number of comments count for the total %.
    comparable = [row for row in rows if row.get("comments_declared")]
    total["comments_pct"] = _pct(
        sum(row.get("comments", 0) for row in comparable),
        sum(row["comments_declared"] for row in comparable),
    )
    files_total = total.get("files_ok", 0) + total.get("files_failed", 0)
    if files_total:
        total["files_pct"] = _pct(total.get("files_ok"), files_total)
    return total


# --- Accounts, history, top, fields --------------------------------------------------------


def account_rows(connection: sqlite3.Connection, platforms: list[str] | None) -> list[dict]:
    """Followers of each account and their change since the previous snapshot."""
    where, params = _where(platforms, "a")
    rows = []
    for account in connection.execute(
        f"SELECT a.id, a.platform, a.handle, a.followers, a.last_seen_at FROM accounts a "
        f"WHERE {where} ORDER BY a.platform, a.handle",
        params,
    ):
        history = [
            json.loads(row["metrics_json"] or "{}").get("followers")
            for row in connection.execute(
                "SELECT metrics_json FROM snapshots WHERE record_id = ? ORDER BY observed_at",
                (account["id"],),
            )
        ]
        previous = history[-2] if len(history) > 1 else None
        rows.append(
            {
                "platform": account["platform"],
                "handle": account["handle"],
                "followers": account["followers"],
                "followers_change": (
                    account["followers"] - previous
                    if account["followers"] is not None and previous is not None
                    else None
                ),
                "snapshots": len(history),
                "last_collected_at": account["last_seen_at"],
            }
        )
    return rows


def history(
    connection: sqlite3.Connection,
    *,
    platforms: list[str] | None,
    post_ids: list[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Values of each account (and of the given posts) in every collection run, oldest first."""
    conditions = ["s.record_type = 'account'"]
    params: list[Any] = []
    if post_ids:
        conditions.append(f"s.record_id IN ({', '.join('?' * len(post_ids))})")
        params.extend(post_ids)

    platform_filter = ""
    if platforms:
        platform_filter = (
            f"AND COALESCE(a.platform, p.platform) IN ({', '.join('?' * len(platforms))})"
        )
        params.extend(platforms)

    series: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in connection.execute(
        f"""
        SELECT s.record_id, s.run_id, s.observed_at, s.metrics_json
        FROM snapshots s
        LEFT JOIN accounts a ON a.id = s.record_id
        LEFT JOIN posts p ON p.id = s.record_id
        WHERE ({" OR ".join(conditions)}) {platform_filter}
        ORDER BY s.record_id, s.observed_at
        """,
        params,
    ):
        series[row["record_id"]].append(
            {
                "run_id": row["run_id"],
                "observed_at": row["observed_at"],
                **json.loads(row["metrics_json"] or "{}"),
            }
        )
    return dict(series)


def top_posts(connection: sqlite3.Connection, *, n: int, platforms: list[str] | None) -> list[dict]:
    where, params = _where(platforms)
    engagement = " + ".join(f"COALESCE({metric}, 0)" for metric in ENGAGEMENT_METRICS)
    return [
        dict(row)
        for row in connection.execute(
            f"""
            SELECT id, platform, author_handle, created_at, likes, comments, shares, views,
                   {engagement} AS engagement, substr(COALESCE(title, text_raw), 1, 80) AS text, url
            FROM posts WHERE {where} ORDER BY engagement DESC, views DESC LIMIT ?
            """,
            [*params, n],
        )
    ]


def top_comments(
    connection: sqlite3.Connection, *, n: int, platforms: list[str] | None
) -> list[dict]:
    where, params = _where(platforms)
    return [
        dict(row)
        for row in connection.execute(
            f"""
            SELECT id, platform, post_id, author_handle, created_at, likes, replies_count,
                   COALESCE(likes, 0) + COALESCE(replies_count, 0) AS engagement,
                   substr(text_raw, 1, 80) AS text
            FROM comments WHERE {where} ORDER BY engagement DESC LIMIT ?
            """,
            [*params, n],
        )
    ]


def field_fill_rates(
    connection: sqlite3.Connection, platforms: list[str] | None
) -> list[dict[str, Any]]:
    """% of records with a non-empty value in each normalized field, per table and platform."""
    where, params = _where(platforms)
    counts: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    totals: dict[tuple[str, str], int] = defaultdict(int)

    tables = ("accounts", "posts", "comments", "pages")
    for table in [table for table in tables if _has_table(connection, table)]:
        for row in connection.execute(
            f"SELECT platform, data_json FROM {table} WHERE {where}", params
        ):
            key = (table, row["platform"])
            totals[key] += 1
            record = json.loads(row["data_json"])
            for name, value in record.items():
                if name in ("raw", "extra", "collection", "extracted"):
                    continue
                if isinstance(value, dict):
                    for sub, sub_value in value.items():
                        if sub_value not in (None, [], {}, ""):
                            counts[key][f"{name}.{sub}"] += 1
                        else:
                            counts[key].setdefault(f"{name}.{sub}", 0)
                elif value not in (None, [], {}, ""):
                    counts[key][name] += 1
                else:
                    counts[key].setdefault(name, 0)

    return [
        {
            "table": table,
            "platform": platform,
            "field": field,
            "pct": _pct(n, totals[(table, platform)]),
        }
        for (table, platform), fields in sorted(counts.items())
        for field, n in sorted(fields.items())
    ]


# --- Websites (`sites:`) -------------------------------------------------------------------

# Statuses of web_urls that are neither pending, downloaded nor failed (see connectors/web/).
WEB_OTHER_STATUSES = ("not_html", "other_language", "excluded")


def _has_table(connection: sqlite3.Connection, table: str) -> bool:
    query = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
    return connection.execute(query, (table,)).fetchone() is not None


def _same_page(url: str | None, final_url: str | None) -> bool:
    """Whether a page was served at the URL asked for (not redirected elsewhere)."""
    if not url or not final_url:
        return True
    return url.rstrip("/").split("://", 1)[-1] == final_url.rstrip("/").split("://", 1)[-1]


def site_rows(
    connection: sqlite3.Connection, config: UMUCollectProjectConfig, *, since: datetime
) -> list[dict[str, Any]]:
    """One row per website: URLs found (+new), downloaded (+new), % downloaded, pending, failed,
    listed (`download: links`: found, not to be downloaded by the crawler), other states; pages normalized and how many have text (MIN_TEXT_CHARS), date and image; pages
    served from
    another URL (redirected: e.g. a login notice); last dates; pages and seconds of its last run.
    """
    # Only projects that crawl websites (an empty web_urls can exist in any project database).
    if not _has_table(connection, "web_urls"):
        return []
    if connection.execute("SELECT 1 FROM web_urls LIMIT 1").fetchone() is None:
        return []
    since_iso = since.isoformat()
    others = ", ".join(f"'{status}'" for status in WEB_OTHER_STATUSES)
    rows: dict[str, dict[str, Any]] = {}
    for row in connection.execute(
        f"""
        SELECT site, COUNT(*) AS found, SUM(found_at >= ?) AS found_new,
               SUM(status = 'downloaded') AS downloaded,
               SUM(status = 'downloaded' AND downloaded_at >= ?) AS downloaded_new,
               SUM(status = 'pending') AS pending, SUM(status = 'failed') AS failed,
               SUM(status = 'listed') AS listed, SUM(status IN ({others})) AS other,
               MAX(found_at) AS last_found_at, MAX(downloaded_at) AS last_downloaded_at
        FROM web_urls GROUP BY site
        """,
        (since_iso, since_iso),
    ):
        counts = ("found", "found_new", "downloaded", "downloaded_new", "pending", "failed")
        entry = {key: row[key] or 0 for key in (*counts, "listed", "other")}
        entry["last_found_at"] = row["last_found_at"]
        entry["last_downloaded_at"] = row["last_downloaded_at"]
        # Of the URLs to download: the listed ones (`download: links`) are not.
        entry["downloaded_pct"] = _pct(entry["downloaded"], entry["found"] - entry["listed"])
        rows[row["site"]] = {"site": row["site"], **entry}

    if _has_table(connection, "pages"):
        for row in connection.execute(
            """
            SELECT site, url, created_at,
                   json_extract(data_json, '$.final_url') AS final_url,
                   length(json_extract(data_json, '$.text_raw')) AS text_length,
                   json_extract(data_json, '$.image') AS image
            FROM pages
            """
        ):
            entry = rows.setdefault(row["site"], {"site": row["site"]})
            entry["pages"] = entry.get("pages", 0) + 1
            has_text = (row["text_length"] or 0) >= MIN_TEXT_CHARS
            entry["with_text"] = entry.get("with_text", 0) + has_text
            entry["with_date"] = entry.get("with_date", 0) + bool(row["created_at"])
            entry["with_image"] = entry.get("with_image", 0) + bool(row["image"])
            entry["redirected"] = entry.get("redirected", 0) + (
                not _same_page(row["url"], row["final_url"])
            )
        for entry in rows.values():
            for name in ("text", "date", "image"):
                entry[f"{name}_pct"] = _pct(entry.get(f"with_{name}", 0), entry.get("pages"))

    for source in config.sources:
        if source.kind != "web" or (source.account or source.id) not in rows:
            continue
        runs = list_raw_runs(config, source)
        if runs:
            index = read_json(raw_run_path(config, source, runs[-1]))
            rows[source.account or source.id].update(
                runs=len(runs),
                last_run_id=runs[-1],
                last_run_pages=len(index.get("pages") or []),
                last_run_seconds=index.get("seconds"),
            )
    return [rows[site] for site in sorted(rows)]


def site_breakdown(
    connection: sqlite3.Connection, column: str, *, since: datetime, top: int | None = None
) -> list[dict[str, Any]]:
    """Pages per website and `page_type` or `section` (+new since `since`), most frequent first;
    `top`: at most that many per website."""
    if not _has_table(connection, "pages"):
        return []
    rows = connection.execute(
        f"""
        SELECT site, {column} AS value, COUNT(*) AS pages, SUM(first_seen_at >= ?) AS new
        FROM pages GROUP BY site, {column} ORDER BY site, pages DESC, value
        """,
        (since.isoformat(),),
    ).fetchall()
    result, shown = [], defaultdict(int)
    for row in rows:
        if top is not None and shown[row["site"]] >= top:
            continue
        shown[row["site"]] += 1
        result.append(
            {"site": row["site"], column: row["value"], "pages": row["pages"], "new": row["new"]}
        )
    return result


def last_run(config: UMUCollectProjectConfig) -> dict[str, Any] | None:
    folder = manifests_dir(config)
    manifests = sorted(folder.glob("*.json")) if folder.exists() else []
    if not manifests:
        return None
    manifest = read_json(manifests[-1])
    return {
        key: manifest.get(key)
        for key in ("run_id", "status", "started_at", "seconds", "cost_usd", "problems")
    }


# --- Entry point ---------------------------------------------------------------------------


def compute_stats(
    config: UMUCollectProjectConfig,
    *,
    by: str = "platform",
    since: str | None = None,
    platforms: list[str] | None = None,
    top: int = 0,
    with_history: bool = False,
    with_fields: bool = False,
) -> dict[str, Any]:
    """All the statistics of a project as plain data (rendered by the CLI as table, JSON or CSV)."""
    database = _database_path(config)
    since_dt = parse_since(since)
    result: dict[str, Any] = {
        "project_id": config.project.id,
        "generated_at": datetime.now(UTC).isoformat(),
        "since": since_dt.isoformat(),
        "by": by,
        "last_run": last_run(config),
    }

    if not database.exists():
        result["error"] = f"No database yet at {database}: run collect, normalize and index first"
        return result

    costs = source_costs(config)

    with _connect(database) as connection:
        rows = summary_rows(connection, by=by, since=since_dt, platforms=platforms, costs=costs)
        result["rows"] = rows
        result["totals"] = totals_row(rows, by)
        result["accounts"] = account_rows(connection, platforms)
        result["cost_by_source"] = costs
        if platforms is None or "web" in platforms:
            result["sites"] = site_rows(connection, config, since=since_dt)
            if result["sites"]:
                result["site_types"] = site_breakdown(connection, "page_type", since=since_dt)
                result["site_sections"] = site_breakdown(
                    connection, "section", since=since_dt, top=SECTIONS_SHOWN
                )

        if top:
            result["top_posts"] = top_posts(connection, n=top, platforms=platforms)
            result["top_comments"] = top_comments(connection, n=top, platforms=platforms)
        if with_history:
            post_ids = [post["id"] for post in result.get("top_posts", [])] or None
            result["history"] = history(connection, platforms=platforms, post_ids=post_ids)
        if with_fields:
            result["fields"] = field_fill_rates(connection, platforms)

    return result


# --- Rendering -----------------------------------------------------------------------------


def format_cost(row: dict[str, Any]) -> str:
    """`0.0123`, `?` (unknown: runs collected before costs were recorded) or `0.0123+?`."""
    cost, unknown = row.get("cost_usd"), row.get("cost_unknown_runs", 0)
    if cost is None:
        return "?" if unknown else "-"
    return f"{cost:.4f}+?" if unknown else f"{cost:.4f}"


MAIN_COLUMNS = (
    ("accounts", "Accounts"),
    ("posts", "Posts (+new)"),
    ("comments", "Comments (+new)"),
    ("comments_pct", "% comments"),
    ("files_ok", "Files"),
    ("files_pct", "% files"),
    ("files_mb", "MB"),
    ("runs", "Runs"),
    ("cost_usd", "Cost USD"),
    ("last_collected_at", "Last collected (UTC)"),
)


def main_table_cells(row: dict[str, Any]) -> list[str]:
    def with_new(name: str) -> str:
        new = row.get(f"{name}_new") or 0
        return f"{row.get(name, 0)} (+{new})" if new else str(row.get(name, 0))

    def pct(name: str) -> str:
        value = row.get(name)
        return "-" if value is None else f"{value:.1f}"

    cells = {
        "accounts": str(row.get("accounts", 0)),
        "posts": with_new("posts"),
        "comments": with_new("comments"),
        "comments_pct": pct("comments_pct"),
        "files_ok": str(row.get("files_ok", "-")),
        "files_pct": pct("files_pct"),
        "files_mb": str(row.get("files_mb", "-")),
        "runs": str(row.get("runs", "-")),
        "cost_usd": format_cost(row),
        "last_collected_at": (row.get("last_collected_at") or "-")[:16].replace("T", " "),
    }
    return [cells[key] for key, _ in MAIN_COLUMNS]
