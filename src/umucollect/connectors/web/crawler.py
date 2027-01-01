"""Crawler of a website (`sites:`, kind web): any kind of site (news, forums, recipes...).

Like spatie/crawler or Crawlee: a page is downloaded, saved whole (its HTML) and its links are
followed. On every run:

1. The start pages (`start_urls`, else the front pages of `sections`, else the site's URL) are
   downloaded again: they are the ones that change and link the new pages (depth 0).
2. Then the pending URLs of the site (`web_urls` table), nearest first (depth), newest first
   (date in the URL or in the sitemap), until `max_pages` pages are downloaded in the run.
   Optionally (`discovery: [links, sitemap]`), the site's sitemaps add URLs at depth 1; and
   (`discovery: [links, rss]`) its RSS/Atom feeds (`feeds:` of the YAML, else the ones its
   start pages announce), with the headline and date of every entry, at depth 1.

Every downloaded page: its HTML goes to raw/<source>/<run_id>/<page_id>.html.gz, and its links
that belong to the crawl (discover.in_crawl: the rules of the YAML) are registered as pending,
one level deeper, up to `max_depth` (at most `max_new_urls` new ones per run). A page is
downloaded once (except the start pages); failed ones are retried in later runs. The next pages
of the same item (a forum thread: the same URL changing only its page number, `page_params`)
are followed at the same depth, up to `follow_pages` pages. The links of highlighted boxes
(`highlights`, e.g. trending threads) are kept in `web_highlights`, with their position, every
time a page has them, and downloaded before the other pending URLs. A pending URL
that the rules no longer accept (e.g. a new `exclude_urls`) is marked excluded, not downloaded.

Every URL keeps the text of the link where it was found (`link_text`: the headline of a news item,
the title of a thread) and the headline its sitemap gives (`title`). With `download: links`, only
the pages whose links are followed are downloaded (the start pages and those above `max_depth`);
the ones of the last level are registered as `listed`, with their link text, for the news of
each project (pipeline/news.py) to choose from. `download: all` (the default) downloads them too.

What is taken out of the HTML (JSON-LD, title, text...) is done when normalizing, from the saved
HTML, not here (context/NOTICIAS.md, section 6).
"""

from __future__ import annotations

import gzip
import hashlib
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

from umucollect.connectors.web.client import WebClient
from umucollect.connectors.web.discover import (
    clean_url,
    continuation,
    date_in_url,
    feeds_of,
    from_feeds,
    from_sitemaps,
    highlighted_links,
    in_crawl,
    language_ok,
    link_texts,
    links_of,
    recent,
    section_of,
)

HTML_LANG = re.compile(r"""<html[^>]*\slang=["']?([A-Za-z_-]+)""", re.IGNORECASE)
HTML_TYPES = ("text/html", "application/xhtml+xml")


def page_id(site: str | None, url: str) -> str:
    """Id of a page: its site and a hash of its URL (abc_1a2b3c4d5e6f7a8b), short and safe as a
    file or folder name; the URL is kept next to it."""
    return f"{site or 'web'}_{hashlib.sha1(url.encode('utf-8')).hexdigest()[:16]}"


def html_language(html: str) -> str | None:
    match = HTML_LANG.search(html or "")
    return match.group(1) if match else None


def start_urls(options: dict[str, Any]) -> list[str]:
    site_url = options["url"]
    if options.get("start_urls"):
        return [urljoin(site_url, url) for url in options["start_urls"]]
    sections = options.get("sections") or []
    return [urljoin(site_url.rstrip("/") + "/", f"{section}/") for section in sections] or [
        site_url
    ]


def _save_html(html_dir: Path | None, name: str, text: str) -> str | None:
    if html_dir is None:
        return None
    html_dir.mkdir(parents=True, exist_ok=True)
    path = html_dir / f"{name}.html.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(text)
    return f"{html_dir.name}/{path.name}"


def _pagination_key(url: str) -> tuple[str, list[tuple[str, str]]]:
    """Compare only. Preserve the request URL and the order of repeated values."""
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    return parts._replace(query="").geturl(), sorted(pairs, key=lambda pair: pair[0])


def collect_site(
    source: Any,
    store: Any,
    run_id: str,
    client: WebClient | None = None,
    now: datetime | None = None,
    html_dir: Path | None = None,
) -> dict[str, Any]:
    """Crawl one site for one run. `html_dir`: folder for the HTML of the pages (named after the
    run, inside the raw folder of the source); None: not saved (tests)."""
    options = source.options
    site = source.account or source.id
    started = datetime.now(UTC)
    client = client or WebClient(
        options["user_agent"],
        delay=float(options.get("delay") or 0),
        timeout=float(options.get("timeout_seconds") or 30),
    )
    since_days = options.get("since_days")
    since = (now or started) - timedelta(days=since_days) if since_days else None
    max_depth = int(options["max_depth"] if options.get("max_depth") is not None else 1)
    max_pages = int(options.get("max_pages") or 50)
    max_new = int(options.get("max_new_urls") or 500)
    languages = options.get("languages")
    # links: the pages of the last level are only listed (with their link text), not downloaded.
    only_links = options.get("download") == "links"

    new_urls: list[dict[str, Any]] = []

    def register(rows: list[dict[str, Any]]) -> None:
        """Pending URLs of the crawl not seen before (up to max_new_urls in the run)."""
        wanted = []
        for row in rows:
            url = row["url"]
            lastmod = row.get("lastmod") or date_in_url(url)
            if (
                in_crawl(url, options)
                and recent(lastmod, since)
                and language_ok(row.get("language"), languages)
                and client.allowed(url)
            ):
                wanted.append(
                    {**row, "lastmod": lastmod, "section": section_of(url, options["url"])}
                )
        if only_links:
            for row in wanted:
                if (row.get("depth") or 0) >= max_depth:
                    row["status"] = "listed"
        room = max_new - len(new_urls)
        known = store.web_known_urls(site) if wanted else set()
        unique = {row["url"]: row for row in wanted}.values()
        fresh = [row for row in unique if row["url"] not in known]
        store.web_add_urls(site, fresh[:room], run_id)
        store.web_fill_texts([row for row in unique if row["url"] in known])
        # A previous crawl may have listed a continuation as a last-level link.
        if only_links:
            store.web_promote_continuations(site, [
                row for row in unique
                if row["url"] in known and row.get("continuation") and row["depth"] < max_depth
            ])
        for row in fresh:
            row.pop("continuation", None)
        new_urls.extend(fresh[: max(room, 0)])

    follow_pages = int(options.get("follow_pages") or 1)
    page_params = options.get("page_params") or []

    def next_links(
        links: list[str], page_url: str, depth: int, texts: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """Links to register from a page: the next pages of the same item (same URL changing
        only its page number, up to `follow_pages`) at the same depth, as a continuation; the
        other links one level deeper, up to `max_depth`. Each with the text of its link."""
        first, _ = continuation(page_url, page_params)
        first_key = _pagination_key(first)
        texts = texts or {}
        rows = []
        for link in links:
            link_first, number = continuation(link, page_params)
            row = {"url": link, "found_via": page_url, "link_text": texts.get(link)}
            if number > 1 and _pagination_key(link_first) == first_key:
                if number <= follow_pages:
                    rows.append({**row, "depth": depth, "continuation": True})
            elif depth < max_depth:
                rows.append({**row, "depth": depth + 1})
        return rows

    if only_links:
        store.web_list_deep_pending(site, max_depth)

    # Start pages: registered (depth 0) and downloaded on every run.
    starts = start_urls(options)
    store.web_add_urls(
        site,
        [{"url": url, "depth": 0, "section": section_of(url, options["url"])} for url in starts],
        run_id,
    )

    # Optional: URLs of the site's sitemaps (depth 1).
    sitemaps: list[str] = []
    if "sitemap" in (options.get("discovery") or []):
        entries, sitemaps = from_sitemaps(client, options["url"], options.get("sitemaps"), since)
        register([{**entry, "depth": 1} for entry in entries])

    # Optional: RSS/Atom feeds (depth 1), read once the start pages (which announce them) are in.
    use_feeds = "rss" in (options.get("discovery") or [])
    feeds: list[str] = list(options.get("feeds") or [])
    feeds_read: list[str] | None = None

    pages: list[dict[str, Any]] = []
    done: set[str] = set()
    queue = [{"url": url, "depth": 0, "found_via": None} for url in starts]
    while len(pages) < max_pages:
        if not queue and use_feeds and feeds_read is None:
            entries, feeds_read = from_feeds(client, options["url"], feeds)
            register([{**entry, "depth": 1} for entry in entries])
        if not queue:
            # Next pending URLs (new links of this run included), leaving out the ones already
            # tried in this run (a failed one is retried in the next run, not now).
            limit = max_pages - len(pages) + len(done)
            pending = store.web_pending_urls(site, limit, max_depth if only_links else None)
            queue = [r for r in pending if r["url"] not in done]
            if not queue:
                break
        item = queue.pop(0)
        url, depth = item["url"], item.get("depth") or 0
        if url in done:
            continue
        done.add(url)
        if depth and (clean_url(url, url) != url or not in_crawl(url, options)):
            # Registered before a rule of the YAML (or of the code) left it out: not downloaded.
            store.web_mark_url(url, "excluded", run_id=run_id)
            continue
        page = client.get(url)
        record: dict[str, Any] = {
            "url": url,
            "final_url": page.url,
            "page_id": page_id(site, url),
            "depth": depth,
            "found_via": item.get("found_via"),
            "section": section_of(url, options["url"]),
            "http_status": page.status,
            "content_type": page.content_type,
            "fetched_at": datetime.now(UTC).isoformat(),
        }
        pages.append(record)

        content_type = (page.content_type or "text/html").split(";")[0].strip().lower()
        if not page.ok:
            record.update(status="failed", error=page.error)
        elif content_type not in HTML_TYPES:
            record.update(status="not_html")
        elif not language_ok(html_language(page.text), languages):
            record.update(status="other_language", language=html_language(page.text))
        else:
            links = links_of(page.text, page.url or url)
            if use_feeds and depth == 0 and not options.get("feeds"):
                feeds.extend(feeds_of(page.text, page.url or url))
            before = len(new_urls)
            register(next_links(links, url, depth, link_texts(page.text, page.url or url)))
            # Highlighted boxes (e.g. trending threads): kept with their position, run after
            # run, and downloaded first (store.web_pending_urls).
            for name, css in (options.get("highlights") or {}).items():
                found = [
                    link
                    for link in highlighted_links(page.text, page.url or url, css)
                    if in_crawl(link, options)
                ]
                if found:
                    store.web_add_highlights(site, name, found, run_id, url)
                    record.setdefault("highlights", {})[name] = found
            record.update(
                status="downloaded",
                language=html_language(page.text),
                bytes=len(page.text.encode("utf-8")),
                html_file=_save_html(html_dir, record["page_id"], page.text),
                links=len(links),
                new_links=len(new_urls) - before,
            )
        store.web_mark_url(
            url,
            record["status"],
            run_id=run_id,
            http_status=page.status,
            error=record.get("error"),
        )

    if use_feeds and feeds_read is None:  # max_pages reached before: the feeds still count
        entries, feeds_read = from_feeds(client, options["url"], feeds)
        register([{**entry, "depth": 1} for entry in entries])

    return {
        "connector": "web/html",
        "site": site,
        "site_name": options.get("name"),
        "site_url": options.get("url"),
        "start_urls": starts,
        "sitemaps": sitemaps,
        "feeds": feeds_read or [],
        "new_urls": new_urls,
        "pages": pages,
        "started_at": started.isoformat(),
        "seconds": round((datetime.now(UTC) - started).total_seconds(), 1),
    }
