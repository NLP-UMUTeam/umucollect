"""Terminal rendering of `umucollect stats` (see `umucollect.stats` for the data)."""

from __future__ import annotations

import csv
import sys
from typing import Any

from rich.console import Console
from rich.table import Table

from umucollect.stats import MAIN_COLUMNS, main_table_cells

SHORT_TITLES = {
    "accounts": "Acc",
    "posts": "Posts",
    "comments": "Comm",
    "comments_pct": "%Comm",
    "files_ok": "Files",
    "files_pct": "%Files",
    "files_mb": "MB",
    "runs": "Runs",
    "cost_usd": "USD",
    "last_collected_at": "Last (UTC)",
}


def _short_date(value: str | None) -> str:
    return (value or "-")[:16].replace("T", " ")


def _text(value: Any, width: int = 60) -> str:
    if value is None:
        return "-"
    text = " ".join(str(value).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def print_stats(result: dict[str, Any], console: Console | None = None) -> None:
    console = console or Console()
    by = result["by"]
    console.print(
        f"[bold]{result['project_id']}[/bold]  (+N = new since {_short_date(result['since'])} UTC)"
    )

    if result.get("error"):
        console.print(result["error"])
        return

    table = Table(title=f"By {by}")
    table.add_column(by.capitalize(), no_wrap=True)
    for key, _ in MAIN_COLUMNS:
        table.add_column(SHORT_TITLES[key], justify="right", no_wrap=True)
    for row in result["rows"]:
        table.add_row(str(row[by]), *main_table_cells(row))
    table.add_row(*(f"[bold]{c}[/bold]" for c in ["TOTAL", *main_table_cells(result["totals"])]))
    console.print(table)

    _print_sites(result, console)

    accounts = Table(title="Accounts")
    for title in ("Platform", "Handle", "Followers", "Change", "Snapshots", "Last (UTC)"):
        numeric = title in ("Followers", "Change", "Snapshots")
        accounts.add_column(title, justify="right" if numeric else "left", no_wrap=True)
    for row in result["accounts"]:
        change = row["followers_change"]
        accounts.add_row(
            row["platform"],
            _text(row["handle"], 30),
            f"{row['followers']:,}" if row["followers"] is not None else "-",
            "-" if change is None else f"{change:+,}",
            str(row["snapshots"]),
            _short_date(row["last_collected_at"]),
        )
    if result["accounts"] or not result.get("sites"):
        console.print(accounts)

    last = result.get("last_run")
    if last:
        cost = "?" if last.get("cost_usd") is None else f"{last['cost_usd']:.4f} USD"
        console.print(
            f"Last run {last['run_id']}: {last['status']}, {last['seconds']} s, cost {cost}"
        )
        for problem in last.get("problems") or []:
            console.print(f"   [red]{problem}[/red]")

    _print_top(result, console)
    _print_history(result, console)
    _print_fields(result, console)


def _print_sites(result: dict[str, Any], console: Console) -> None:
    """Websites (`sites:`): state of their URLs, what the pages have, types and sections."""
    if not result.get("sites"):
        return

    def with_new(row: dict[str, Any], name: str) -> str:
        new = row.get(f"{name}_new") or 0
        return f"{row.get(name, 0)} (+{new})" if new else str(row.get(name, 0))

    def pct(value: Any) -> str:
        return "-" if value is None else f"{value:.0f}"

    table = Table(title="Websites (+N = new)")
    columns = (
        ("Site", "left"),
        ("Found", "right"),
        ("Downloaded", "right"),
        ("%", "right"),
        ("Pending", "right"),
        ("Failed", "right"),
        ("Listed", "right"),
        ("Other", "right"),
        ("%Text", "right"),
        ("%Date", "right"),
        ("%Image", "right"),
        ("Redir.", "right"),
        ("Last run", "right"),
        ("Last (UTC)", "right"),
    )
    for title, justify in columns:
        table.add_column(title, justify=justify, no_wrap=True)
    for row in result["sites"]:
        last_run = "-"
        if row.get("last_run_pages") is not None:
            last_run = f"{row['last_run_pages']} p, {row.get('last_run_seconds') or 0:.0f} s"
        table.add_row(
            row["site"],
            with_new(row, "found"),
            with_new(row, "downloaded"),
            pct(row.get("downloaded_pct")),
            str(row.get("pending", 0)),
            str(row.get("failed", 0)),
            str(row.get("listed", 0)),
            str(row.get("other", 0)),
            pct(row.get("text_pct")),
            pct(row.get("date_pct")),
            pct(row.get("image_pct")),
            str(row.get("redirected", 0)),
            last_run,
            _short_date(row.get("last_downloaded_at")),
        )
    console.print(table)

    for key, column, title in (
        ("site_types", "page_type", "Pages by type (what the page says it is)"),
        ("site_sections", "section", "Pages by section (most frequent)"),
    ):
        breakdown = Table(title=title)
        for name, justify in (("Site", "left"), (column, "left"), ("Pages", "right")):
            breakdown.add_column(name, justify=justify, no_wrap=True)
        for row in result.get(key) or []:
            pages = f"{row['pages']} (+{row['new']})" if row["new"] else str(row["pages"])
            breakdown.add_row(row["site"], _text(row[column] or "-", 40), pages)
        console.print(breakdown)


def _print_top(result: dict[str, Any], console: Console) -> None:
    sections = (
        (
            "top_posts",
            "Top posts",
            ("platform", "author_handle", "likes", "comments", "shares", "views"),
        ),
        ("top_comments", "Top comments", ("platform", "author_handle", "likes", "replies_count")),
    )
    for key, title, columns in sections:
        if not result.get(key):
            continue
        table = Table(title=title)
        for column in columns:
            table.add_column(column, no_wrap=True)
        table.add_column("text", overflow="ellipsis", no_wrap=True)
        for row in result[key]:
            cells = ["-" if row[c] is None else _text(row[c], 20) for c in columns]
            table.add_row(*cells, _text(row["text"]))
        console.print(table)


def _print_history(result: dict[str, Any], console: Console) -> None:
    history = result.get("history")
    if history is None:
        return
    if all(len(points) < 2 for points in history.values()):
        console.print("History: only one run so far, nothing to compare yet.")
        return

    for record_id, points in history.items():
        if len(points) < 2:
            continue
        last = points[-1]
        metrics = [k for k in last if k not in ("run_id", "observed_at") and last[k] is not None]
        table = Table(title=f"History {record_id}")
        table.add_column("Run", no_wrap=True)
        for metric in metrics:
            table.add_column(metric, justify="right", no_wrap=True)
        for point in points:
            table.add_row(point["run_id"], *(str(point.get(m, "-")) for m in metrics))
        console.print(table)


def _print_fields(result: dict[str, Any], console: Console) -> None:
    if not result.get("fields"):
        return
    table = Table(title="Field fill rate (%)")
    for title in ("Table", "Platform", "Field", "%"):
        table.add_column(title, justify="right" if title == "%" else "left", no_wrap=True)
    for row in result["fields"]:
        table.add_row(row["table"], row["platform"], row["field"], str(row["pct"]))
    console.print(table)


def write_stats_csv(result: dict[str, Any], stream=None) -> None:
    """Main table (rows + totals) as CSV."""
    rows = [*result.get("rows", []), *([result["totals"]] if "totals" in result else [])]
    by = result["by"]
    columns = sorted({key for row in rows for key in row}, key=lambda key: (key != by, key))
    writer = csv.DictWriter(stream or sys.stdout, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
