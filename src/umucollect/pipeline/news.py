"""News of a project (`news:` in its YAML): phase 2 of the websites.

Phase 1 is the crawler of the `sites:` of the project's YAML, run here first, into `paths.web`
(a folder that several projects can share, e.g. /data/umucollect-projects/crawler): it registers
every URL found on its sites in that database (`web_urls`), with the text of the link where it
was found and the headline of its sitemap or RSS feed; with `download: links` it downloads only
the pages whose links it follows. (With `news.web`, phase 1 is another YAML's, e.g. a crawler
with a cron of its own, and is not run here.) Phase 2, for the project, on every run:

1. Seeds (`news.seeds`): pages of the project on those sites (tag pages, searches) are downloaded
   and their links registered in the shared `web_urls` (found_via `project:<id>`), so every
   project and the crawler see them.
2. Candidates: URLs of the shared `web_urls` whose URL, link text or headline has one of the
   `keywords` (no case nor accents), plus the pages the crawler already downloaded whose title or
   text has one (`match_on`), plus `include_urls`; minus `exclude_urls` and what the project
   already has.
3. Each candidate is downloaded (or its HTML taken from the crawler, if it downloaded it) into
   `paths.news`: raw/<site>_web/<run_id>.json and the HTML of every page next to it, as the
   crawler does. With `confirm`, a page whose URL, title, description, headings or main text
   has no keyword is kept as `discarded` (not normalized, its HTML saved).
4. Then the pages of this run are normalized, their media downloaded and indexed in the news
   database (`paths.news`/db.sqlite: `pages`, `media`...), with the same code as the crawler
   (normalize/web.py, pipeline/media.py, pipeline/index.py), and `news_matches` says, for every
   URL, which keyword matched and where.

Nothing here depends on a site: what is site-specific (seeds, rules) is in the YAML.
"""

from __future__ import annotations

import gzip
import re
import sqlite3
import unicodedata
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse

from umucollect.config.loader import load_project_config
from umucollect.config.paths import format_path, part_dirs
from umucollect.config.schema import (
    NewsConfig,
    SiteDefaults,
    SourceConfig,
    UMUCollectProjectConfig,
)
from umucollect.connectors.web.client import WebClient
from umucollect.connectors.web.crawler import HTML_TYPES, html_language, page_id
from umucollect.connectors.web.discover import (
    date_in_url,
    in_crawl,
    link_texts,
    links_of,
    section_of,
)
from umucollect.io.json import write_json
from umucollect.pipeline.runs import new_raw_run_path, raw_source_dir
from umucollect.store import SQLiteStore

NEWS_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS news_matches (
        url TEXT PRIMARY KEY,
        site TEXT NOT NULL,
        page_id TEXT,
        status TEXT NOT NULL,
        keyword TEXT,
        matched_on TEXT,
        link_text TEXT,
        title TEXT,
        found_via TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        first_run_id TEXT,
        last_run_id TEXT,
        matched_at TEXT,
        error TEXT
    )
    """,
    "CREATE TABLE IF NOT EXISTS news_state (key TEXT PRIMARY KEY, value TEXT)",
]
# A page that could not be downloaded is tried again in later runs, up to this many times.
MAX_ATTEMPTS = 3
DONE_STATUSES = ("matched", "discarded", "not_html")


class NewsError(RuntimeError):
    """The `news:` block cannot be run (no block, crawler YAML not found...)."""


# --- Keywords --------------------------------------------------------------------------------


def plain(value: Any) -> str:
    """Text for comparing: lower case, no accents, anything that is not a letter or a digit as
    a space (los-40 -> los 40, Núcleo -> nucleo)."""
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def keyword_in(keywords: list[str], *values: Any, compact: bool = False) -> str | None:
    """The first keyword found in any of the values as whole words ("bbk live" in "Bilbao BBK
    Live 2027", not "los40" in "los 40 años"), or None. `compact` (for URLs): a keyword of
    several words also written together, as a whole word ("bbk live" in /bbklive-2027/); never
    a word split in the URL ("LOS40" is not in /a-los-40-anos/)."""
    texts = [f" {plain(value)} " for value in values if value]
    for keyword in keywords:
        wanted = plain(keyword)
        if not wanted:
            continue
        variants = [wanted]
        if compact and " " in wanted:
            variants.append(wanted.replace(" ", ""))
        for text in texts:
            if any(f" {variant} " in text for variant in variants):
                return keyword
    return None


# --- Configuration ---------------------------------------------------------------------------


def news_settings(config: UMUCollectProjectConfig) -> NewsConfig:
    if config.news is None:
        raise NewsError("the YAML has no `news:` block")
    return config.news


def web_config(config: UMUCollectProjectConfig) -> UMUCollectProjectConfig:
    """Phase 1 as a project of its own: the `sites:` of the project in `paths.web`; or, with
    `news.web`, that crawler YAML (relative to the project YAML)."""
    news = news_settings(config)
    if news.web is None:
        sites = [source for source in config.sources if source.kind == "web"]
        if not sites:
            raise NewsError("news: the YAML has no `sites:` (or give `news.web`, a crawler YAML)")
        web_dir = part_dirs(config)["web"]
        return UMUCollectProjectConfig.model_validate(
            {
                "project": {**config.project.model_dump(), "id": f"{config.project.id}_web"},
                "paths": {"base": web_dir, "rrss": web_dir},
                "media": config.media.model_dump(),
                "normalization": config.normalization.model_dump(),
                "sources": [{**s.model_dump(), "schedule": None} for s in sites],
            }
        )
    path = Path(news.web)
    if not path.is_absolute() and config.config_dir:
        path = Path(config.config_dir) / path
    if not path.exists():
        raise NewsError(f"news.web: crawler YAML not found: {path}")
    return load_project_config(path)


def crawl_sites(web: UMUCollectProjectConfig, run_id: str) -> dict[str, Any]:
    """Phase 1 of the project's own `sites:`: crawl them (at the same time, as `collect`) into
    `paths.web`, and normalize and index the pages downloaded (the start pages, with
    `download: links`), with the pipeline of any project: so the run also writes its manifest
    in `paths.web`/manifests, where the crawler's own runs are, and every site has its last run
    there whoever crawled it."""
    from umucollect.io.json import read_json
    from umucollect.pipeline.run import manifest_path, run_pipeline

    web = web.model_copy(
        update={"pipeline": web.pipeline.model_copy(update={"steps": ["collect", "normalize", "index"]})}
    )
    run_pipeline(web, echo=lambda line: None, run_id=run_id)
    manifest = read_json(manifest_path(web, run_id))
    result: dict[str, Any] = {"sites": {}, "failed": []}
    collect = next((s for s in manifest["steps"] if s["step"] == "collect"), {})
    for source in (collect.get("details") or {}).get("sources") or []:
        if source.get("status") == "written":
            result["sites"][source["source_id"]] = "written"
        else:
            error = str(source.get("error") or source.get("reason") or "").splitlines()[:1]
            result["failed"].append(f"{source['source_id']}: {' '.join(error)}")
    return result


def site_of_host(url: str) -> str:
    """Id of a site not in the crawler YAML, from its host (www.elmundo.es -> elmundo_es)."""
    host = urlparse(url).netloc.lower().removeprefix("www.")
    return re.sub(r"[^a-z0-9]+", "_", host).strip("_") or "web"


def _host(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def site_sources(
    config: UMUCollectProjectConfig, web: UMUCollectProjectConfig, sites: set[str]
) -> dict[str, SourceConfig]:
    """One web source per site of the news (`<site>_web`): the source of the crawler YAML (its
    options: rules, user agent, delay, `extract:`), or one with the defaults for a site that is
    not there (a page of `include_urls`)."""
    known = {s.account: s for s in web.sources if s.kind == "web" and s.account}
    news = news_settings(config)
    sources = {}
    for site in sorted(sites):
        if site in known:
            sources[site] = known[site]
            continue
        url = f"https://{site}/"
        for candidate in news.include_urls:
            if site_of_host(candidate) == site:
                url = f"{urlparse(candidate).scheme}://{urlparse(candidate).netloc}/"
        options = {
            **SiteDefaults().model_dump(),
            "name": _host(url),
            "url": url,
            "delay": news.delay,
            "user_agent": news.user_agent,
        }
        sources[site] = SourceConfig(
            id=f"{site}_web",
            platform="web",
            backend="crawler",
            kind="web",
            link=url,
            account=site,
            options=options,
        )
    return sources


def news_project(
    config: UMUCollectProjectConfig,
    web: UMUCollectProjectConfig,
    sources: dict[str, SourceConfig],
) -> UMUCollectProjectConfig:
    """The news part of the project as a project of its own: its folder is `paths.news`, its
    sources the sites of its pages, and media and normalization those of the crawler YAML. So
    normalize, media and index work on it as on any crawled site. Media: `news.media`, else
    images and thumbnails (with `news.web`: those of that crawler YAML)."""
    news_dir = part_dirs(config)["news"]
    news = news_settings(config)
    if news.media is not None:
        media = news.media.model_dump()
    elif news.web is not None:
        media = web.media.model_dump()
    else:
        media = {"mode": "archive", "types": {"images": True, "thumbnails": True, "videos": False}}
    return UMUCollectProjectConfig.model_validate(
        {
            "project": config.project.model_dump(),
            "paths": {"base": config.paths.base, "rrss": news_dir, "news": news_dir},
            "media": media,
            "normalization": web.normalization.model_dump(),
            # Without the crawler's schedule: the news run with the project.
            "sources": [{**s.model_dump(), "schedule": None} for s in sources.values()],
        }
    )


# --- News database ---------------------------------------------------------------------------


def news_store(project: UMUCollectProjectConfig) -> SQLiteStore:
    store = SQLiteStore(format_path(project.storage.database.path, project))
    store.init()
    with store.connect() as connection:
        for statement in NEWS_SCHEMA:
            connection.execute(statement)
    return store


def _state(store: SQLiteStore, key: str) -> str | None:
    with store.connect() as connection:
        row = connection.execute("SELECT value FROM news_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _set_state(store: SQLiteStore, key: str, value: str) -> None:
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO news_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def done_urls(store: SQLiteStore) -> set[str]:
    """URLs the project already has (or gave up on): not candidates again."""
    with store.connect() as connection:
        return {
            row["url"]
            for row in connection.execute(
                f"SELECT url FROM news_matches WHERE status IN "
                f"({', '.join('?' * len(DONE_STATUSES))}) OR attempts >= ?",
                (*DONE_STATUSES, MAX_ATTEMPTS),
            )
        }


def record_match(store: SQLiteStore, row: dict[str, Any], run_id: str) -> None:
    now = datetime.now(UTC).isoformat()
    with store.connect() as connection:
        connection.execute(
            """
            INSERT INTO news_matches
                (url, site, page_id, status, keyword, matched_on, link_text, title, found_via,
                 attempts, first_run_id, last_run_id, matched_at, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                status = excluded.status, page_id = excluded.page_id,
                keyword = COALESCE(excluded.keyword, keyword),
                matched_on = COALESCE(excluded.matched_on, matched_on),
                title = COALESCE(excluded.title, title), attempts = attempts + 1,
                last_run_id = excluded.last_run_id, matched_at = excluded.matched_at,
                error = excluded.error
            """,
            (
                row["url"],
                row["site"],
                row.get("page_id"),
                row["status"],
                row.get("keyword"),
                row.get("matched_on"),
                row.get("link_text"),
                row.get("title"),
                row.get("found_via"),
                run_id,
                run_id,
                now,
                row.get("error"),
            ),
        )


# --- 1. Seeds --------------------------------------------------------------------------------


def seed_urls(news: NewsConfig, site_url: str, seeds: list[str]) -> list[str]:
    """URLs of the seeds of a site: relative to its URL; `{keyword}` gives one per keyword."""
    urls = []
    for seed in seeds:
        if "{keyword}" in seed:
            urls += [urljoin(site_url, seed.format(keyword=quote_plus(k))) for k in news.keywords]
        else:
            urls.append(urljoin(site_url, seed))
    return list(dict.fromkeys(urls))


def collect_seeds(
    config: UMUCollectProjectConfig,
    shared: SQLiteStore,
    sources: dict[str, SourceConfig],
    clients: dict[str, WebClient],
    run_id: str,
) -> dict[str, Any]:
    """Download the seeds and register their links (with their text) in the shared web_urls."""
    news = news_settings(config)
    result: dict[str, Any] = {"pages": 0, "failed": [], "new_urls": 0}
    for site, seeds in news.seeds.items():
        if site not in sources:
            result["failed"].append(f"{site}: not a site of {news.web}")
            continue
        options = sources[site].options
        client = clients[site]
        for url in seed_urls(news, options["url"], seeds):
            page = client.get(url)
            if not page.ok:
                result["failed"].append(f"{url}: {page.error}")
                continue
            result["pages"] += 1
            base = page.url or url
            texts = link_texts(page.text, base)
            rows = [
                {
                    "url": link,
                    "depth": 1,
                    "found_via": f"project:{config.project.id}",
                    "link_text": texts.get(link),
                    "lastmod": date_in_url(link),
                    "section": section_of(link, options["url"]),
                    "status": "listed",
                }
                for link in links_of(page.text, base)
                if link != url and in_crawl(link, options)
            ]
            result["new_urls"] += shared.web_add_urls(site, rows, run_id)
            shared.web_fill_texts(rows)
    return result


# --- 2. Candidates ---------------------------------------------------------------------------


def find_candidates(
    config: UMUCollectProjectConfig,
    web: UMUCollectProjectConfig,
    shared: SQLiteStore,
    store: SQLiteStore,
) -> list[dict[str, Any]]:
    """URLs that talk about the project, not taken yet: include_urls first, then the newest.
    The start pages of the crawler (depth 0: home, sections) are not news: they link everything."""
    news = news_settings(config)
    done = done_urls(store)
    sites = set(news.sites) if news.sites else None
    since = None
    if news.since_days:
        since = (datetime.now(UTC) - timedelta(days=news.since_days)).isoformat()
    excluded = [re.compile(pattern) for pattern in news.exclude_urls]
    # The rules of each site (exclude_sections, exclude_urls...): a URL listed before a rule was
    # added is not taken either.
    rules = {s.account: s.options for s in web.sources if s.kind == "web" and s.account}

    def wanted(url: str, site: str | None) -> bool:
        return (
            url not in done
            and (sites is None or site in sites or site in news.whole_sites)
            and not any(pattern.search(url) for pattern in excluded)
            and (site not in rules or in_crawl(url, rules[site]))
        )

    candidates: dict[str, dict[str, Any]] = {}
    for url in news.include_urls:
        if url not in done:
            candidates[url] = {
                "url": url,
                "site": _site_of_url(url, web),
                "matched_on": "include",
                "keyword": None,
            }

    fields = [("url", "url"), ("link_text", "link_text"), ("title", "title")]
    fields = [(name, column) for name, column in fields if name in news.match_on]
    with shared.connect() as connection:
        rows = connection.execute(
            "SELECT url, site, link_text, title, status, download_run_id, found_via, lastmod, "
            "found_at, depth FROM web_urls WHERE (? IS NULL OR found_at >= ?)",
            (since, since),
        ).fetchall()
    whole = set(news.whole_sites)
    for row in rows:
        if row["url"] in candidates or not wanted(row["url"], row["site"]) or row["depth"] == 0:
            continue
        if row["site"] in whole:
            candidates[row["url"]] = {**dict(row), "matched_on": "site", "keyword": None}
            continue
        for name, column in fields:
            value = row[column]
            if name == "url":
                value = urlparse(value).path + " " + urlparse(value).query
            keyword = keyword_in(news.keywords, value, compact=name == "url")
            if keyword:
                candidates[row["url"]] = {
                    **dict(row),
                    "matched_on": name,
                    "keyword": keyword,
                }
                break

    # Pages the crawler already downloaded (`download: all`): their title and text, read only
    # once (the pages added since the previous run of this project).
    if {"title", "text"} & set(news.match_on):
        candidates.update(_page_candidates(news, shared, store, wanted, candidates))

    order = list(candidates.values())
    order.sort(
        key=lambda c: (
            c["matched_on"] not in ("include", "site"),
            -(_timestamp(c.get("lastmod")) or _timestamp(c.get("found_at")) or 0),
        )
    )
    return order


def _timestamp(value: str | None) -> float | None:
    if not value:
        return None
    try:
        date = datetime.fromisoformat(value)
    except ValueError:
        return None
    return (date if date.tzinfo else date.replace(tzinfo=UTC)).timestamp()


def _site_of_url(url: str, web: UMUCollectProjectConfig) -> str:
    for source in web.sources:
        if source.kind == "web" and source.account and _host(source.link or "") == _host(url):
            return source.account
    return site_of_host(url)


def _page_candidates(news, shared, store, wanted, already) -> dict[str, dict[str, Any]]:
    with shared.connect() as connection:
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pages'"
        ).fetchone():
            return {}
    key = f"pages_rowid:{shared.path}"
    last = int(_state(store, key) or 0)
    text = "text" in news.match_on
    found: dict[str, dict[str, Any]] = {}
    newest = last
    with shared.connect() as connection:
        for row in connection.execute(
            "SELECT p.rowid AS rowid, p.url, p.site, p.title, p.created_at, "
            "json_extract(p.data_json, '$.description') AS description, "
            + ("json_extract(p.data_json, '$.text_raw') AS text, " if text else "NULL AS text, ")
            + "w.download_run_id, w.link_text, w.lastmod, w.found_at, w.depth "
            "FROM pages p LEFT JOIN web_urls w ON w.url = p.url WHERE p.rowid > ? "
            "ORDER BY p.rowid",
            (last,),
        ):
            newest = max(newest, row["rowid"])
            if row["url"] in already or not wanted(row["url"], row["site"]):
                continue
            if row["depth"] == 0:  # a start page (home, section): it links everything
                continue
            keyword = keyword_in(news.keywords, row["title"], row["description"])
            matched_on = "title"
            if not keyword and text:
                keyword, matched_on = keyword_in(news.keywords, row["text"]), "text"
            if keyword:
                found[row["url"]] = {
                    "url": row["url"],
                    "site": row["site"],
                    "title": row["title"],
                    "link_text": row["link_text"],
                    "download_run_id": row["download_run_id"],
                    "status": "downloaded",
                    "lastmod": row["created_at"] or row["lastmod"],
                    "found_at": row["found_at"],
                    "matched_on": matched_on,
                    "keyword": keyword,
                }
    _set_state(store, key, str(newest))
    return found


# --- 3. Download -----------------------------------------------------------------------------


def _crawler_html(
    web: UMUCollectProjectConfig, sources: dict[str, SourceConfig], candidate: dict[str, Any]
) -> str | None:
    """The HTML the crawler saved of a page, if it downloaded it."""
    site, run = candidate.get("site"), candidate.get("download_run_id")
    if candidate.get("status") != "downloaded" or not run or site not in sources:
        return None
    path = (
        raw_source_dir(web, sources[site])
        / run
        / f"{page_id(site, candidate['url'])}.html.gz"
    )
    if not path.exists():
        return None
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return handle.read()


def confirmed(keywords: list[str], url: str, html: str) -> str | None:
    """A keyword in the URL, title, description, headings or main text of the page."""
    from umucollect.normalize.html import extract

    parts = extract(html, url)
    meta, og = parts["meta"], parts["opengraph"]
    headings = " ".join(str(h.get("text") if isinstance(h, dict) else h) for h in parts["headings"])
    return keyword_in(keywords, urlparse(url).path, compact=True) or keyword_in(
        keywords,
        meta.get("title"),
        meta.get("description"),
        og.get("title"),
        og.get("description"),
        headings,
        parts["text"],
    )


def download_candidates(
    config: UMUCollectProjectConfig,
    web: UMUCollectProjectConfig,
    project: UMUCollectProjectConfig,
    sources: dict[str, SourceConfig],
    clients: dict[str, WebClient],
    store: SQLiteStore,
    candidates: list[dict[str, Any]],
    run_id: str,
) -> dict[str, Any]:
    """Download (or take from the crawler) the candidates and write one raw file per site."""
    news = news_settings(config)
    pages_by_site: dict[str, list[dict[str, Any]]] = {}
    counts: Counter = Counter()
    for candidate in candidates[: news.max_pages]:
        site = candidate["site"]
        source = sources[site]
        url = candidate["url"]
        html_dir = raw_source_dir(project, source) / run_id
        record: dict[str, Any] = {
            "url": url,
            "final_url": url,
            "page_id": page_id(site, url),
            "depth": 1,
            "found_via": candidate.get("found_via"),
            "section": section_of(url, source.options.get("url")),
            "keyword": candidate.get("keyword"),
            "matched_on": candidate.get("matched_on"),
            "link_text": candidate.get("link_text"),
            "fetched_at": datetime.now(UTC).isoformat(),
        }
        html = _crawler_html(web, sources, candidate)
        if html is not None:
            record.update(http_status=200, from_crawler=True, content_type="text/html")
        else:
            page = clients[site].get(url)
            record.update(
                final_url=page.url or url, http_status=page.status, content_type=page.content_type
            )
            content_type = (page.content_type or "text/html").split(";")[0].strip().lower()
            if not page.ok:
                record.update(status="failed", error=page.error)
            elif content_type not in HTML_TYPES:
                record.update(status="not_html")
            else:
                html = page.text
        if html is not None:
            keyword = confirmed(news.keywords, record["final_url"], html)
            if candidate["matched_on"] in ("include", "site") or not news.confirm or keyword:
                status = "downloaded"
                record["keyword"] = record.get("keyword") or keyword
            else:
                status = "discarded"
            html_dir.mkdir(parents=True, exist_ok=True)
            path = html_dir / f"{record['page_id']}.html.gz"
            with gzip.open(path, "wt", encoding="utf-8") as handle:
                handle.write(html)
            record.update(
                status=status,
                language=html_language(html),
                bytes=len(html.encode("utf-8")),
                html_file=f"{run_id}/{path.name}",
            )
        counts[record["status"]] += 1
        pages_by_site.setdefault(site, []).append(record)
        record_match(
            store,
            {
                **record,
                "site": site,
                "status": "matched" if record["status"] == "downloaded" else record["status"],
                "title": candidate.get("title"),
            },
            run_id,
        )

    written = []
    for site, pages in pages_by_site.items():
        source = sources[site]
        _, path = new_raw_run_path(project, source, run_id)
        write_json(
            path,
            {
                "source_id": source.id,
                "platform": "web",
                "backend": "crawler",
                "link": source.link,
                "account": site,
                "category": source.category,
                "kind": "web",
                "options": source.options,
                "run_id": run_id,
                "collected_at": datetime.now(UTC).isoformat(),
                "connector": "web/html",
                "site": site,
                "site_name": source.options.get("name"),
                "site_url": source.options.get("url"),
                "project": config.project.id,
                "keywords": news.keywords,
                "pages": pages,
            },
        )
        written.append(source.id)
    return {"counts": dict(counts), "sources": written, "left": max(0, len(candidates) - news.max_pages)}


# --- The step --------------------------------------------------------------------------------


def run_news(config: UMUCollectProjectConfig, run_id: str) -> dict[str, Any]:
    """Phase 2 of the news of the project, for one run (see the module docstring)."""
    from umucollect.pipeline.index import index_all
    from umucollect.pipeline.media import download_all_media
    from umucollect.pipeline.normalize import normalize_all

    news = news_settings(config)
    web = web_config(config)
    shared = SQLiteStore(format_path(web.storage.database.path, web))
    phase1 = None
    if news.web is None:
        phase1 = crawl_sites(web, run_id)
    elif not shared.path.exists():
        raise NewsError(f"news.web: the crawler has no database yet: {shared.path}")
    shared.init()

    # Sites: those of the seeds and the candidates (known after looking for them).
    base_sites = set(news.seeds) | {s.account for s in web.sources if s.kind == "web" and s.account}
    sources = site_sources(config, web, base_sites)
    clients: dict[str, WebClient] = {}

    def client_for(site: str) -> WebClient:
        if site not in clients:
            options = sources[site].options
            clients[site] = WebClient(
                options.get("user_agent") or news.user_agent,
                delay=float(options.get("delay") if options.get("delay") is not None else news.delay),
                timeout=float(options.get("timeout_seconds") or 30),
            )
        return clients[site]

    for site in news.seeds:
        if site in sources:
            client_for(site)
    seeds = collect_seeds(config, shared, sources, clients, run_id)

    project = news_project(config, web, sources)
    store = news_store(project)
    candidates = find_candidates(config, web, shared, store)

    sites = {c["site"] for c in candidates[: news.max_pages]}
    sources = {**sources, **site_sources(config, web, sites - set(sources))}
    for site in sites:
        client_for(site)
    project = news_project(config, web, sources)
    downloaded = download_candidates(
        config, web, project, sources, clients, store, candidates, run_id
    )

    result: dict[str, Any] = {
        "phase1": phase1,
        "seeds": seeds,
        "candidates": len(candidates),
        "matched_on": dict(Counter(c["matched_on"] for c in candidates)),
        "pages": downloaded["counts"],
        "left_for_next_runs": downloaded["left"],
    }
    if downloaded["sources"]:
        result["normalize"] = normalize_all(project, run_id=run_id)
        if project.media.mode in ("cache", "archive"):
            media = download_all_media(project, run_id=run_id)
            result["media"] = {
                name: dict(values) for name, values in media.items() if "no raw data" not in values
            }
        result["index"] = index_all(project, run_id=run_id)
    return result


def news_summary(config: UMUCollectProjectConfig) -> dict[str, Any]:
    """What the news part of the project has: pages by site and keyword, matches by status."""
    path = Path(part_dirs(config)["news"]) / "db.sqlite"
    if not path.exists():
        return {}
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        tables = {
            row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "news_matches" not in tables:
            return {}
        by_site = [
            dict(row)
            for row in connection.execute(
                "SELECT site, keyword, status, COUNT(*) AS urls, MAX(matched_at) AS last "
                "FROM news_matches GROUP BY site, keyword, status ORDER BY site, keyword, status"
            )
        ]
        pages = connection.execute("SELECT COUNT(*) FROM pages").fetchone()[0] if "pages" in tables else 0
    return {"pages": pages, "matches": by_site}
