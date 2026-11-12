"""URLs of a website: the links of a page, the rules of the YAML that say which ones belong to the
crawl, dates written in URLs, and the site's sitemaps and RSS/Atom feeds (optional ways to find
pages, with their headline and date).

Nothing here depends on the kind of site (news, forum, recipes...): every page of the site that
is not a file can be crawled; what to leave out is said in the YAML (`sections`,
`exclude_sections`, `include_urls`, `exclude_urls`, `since_days`).
"""

from __future__ import annotations

import gzip
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from umucollect.connectors.web.client import WebClient

# Usual places of sitemaps, tried when robots.txt and the YAML give none.
COMMON_SITEMAPS = ("/sitemap_index.xml", "/sitemap.xml")
# Child sitemaps read from a sitemap index (the most recently changed first).
MAX_CHILD_SITEMAPS = 10

# Links of a page: <a href> and <link rel="next|prev|alternate"> (pagination, other versions).
HREF = re.compile(r"""<(?:a|area)\s[^>]*?href\s*=\s*["']([^"'<>]+)["']""", re.IGNORECASE)
LINK_TAG = re.compile(r"""<link\s[^>]*>""", re.IGNORECASE)
LINK_REL = re.compile(r"""\srel\s*=\s*["']?(next|prev|alternate)\b""", re.IGNORECASE)
LINK_TYPE = re.compile(r"""\stype\s*=""", re.IGNORECASE)  # alternate with a type: a feed
LINK_HREF = re.compile(r"""\shref\s*=\s*["']([^"'<>]+)["']""", re.IGNORECASE)
BASE = re.compile(r"""<base\s[^>]*href\s*=\s*["']([^"'<>]+)["']""", re.IGNORECASE)

# Links that are files, not pages.
FILE_EXTENSIONS = re.compile(
    r"\.(jpe?g|png|gif|webp|avif|svg|ico|bmp|tiff?|pdf|zip|rar|7z|gz|tar|mp[34]|m4[av]|"
    r"webm|avi|mov|wav|ogg|xml|rss|json|js|css|woff2?|ttf|eot|docx?|xlsx?|pptx?|csv|apk|exe)$",
    re.IGNORECASE,
)
# Pieces of templates that JavaScript fills in later (${...}, {{...}}).
TEMPLATE = re.compile(r"\$\{|\{\{|\}\}|%24%7B", re.IGNORECASE)
# Query parameters that only track visits (they make the same page look like many).
TRACKING_PARAMS = re.compile(r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|_ga|igshid)$")

# Dates written in URLs: 20261026 (-20261026131104-nt.html, /20261026/), 2026-10-26, 2026/10/26.
URL_DATE = re.compile(r"(?<!\d)(20\d{2})[-/]?(0[1-9]|1[0-2])[-/]?(0[1-9]|[12]\d|3[01])")


def _host(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def _parts(url: str) -> list[str]:
    return [part for part in urlparse(url).path.split("/") if part]


def _inside(url: str, site_url: str) -> list[str] | None:
    """Path parts of `url` after the site's own path (bbc.com/mundo/... -> the part after
    mundo), or None if `url` is not under the site."""
    if urlparse(url).scheme not in ("http", "https") or _host(url) != _host(site_url):
        return None
    prefix, parts = _parts(site_url), _parts(url)
    if [p.lower() for p in parts[: len(prefix)]] != [p.lower() for p in prefix]:
        return None
    return parts[len(prefix) :]


def section_of(url: str, site_url: str | None = None) -> str | None:
    """First part of the path (after the site's own path): abc.es/economia/... -> economia,
    forocoches.com/foro/... -> foro. None for the home page."""
    parts = (_inside(url, site_url) if site_url else _parts(url)) or []
    return parts[0].lower() if parts else None


def clean_url(href: str, base: str) -> str | None:
    """Absolute URL of a link, without #fragment nor tracking parameters; None if it is not a
    web page link (mailto:, javascript:, tel:...)."""
    href = href.strip().replace("&amp;", "&")
    if not href or href.lower().startswith(("mailto:", "javascript:", "tel:", "data:", "#")):
        return None
    if TEMPLATE.search(href):  # a template not filled in (JavaScript), not an address yet
        return None
    parts = urlparse(urljoin(base, href))
    if parts.scheme not in ("http", "https"):
        return None
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not TRACKING_PARAMS.match(key)
        ]
    )
    return urlunparse((parts.scheme, parts.netloc, parts.path or "/", "", query, ""))


def links_of(html: str, page_url: str) -> list[str]:
    """Links of a page, in order and without repeats: <a href>, <area href> and <link
    rel=next|prev|alternate> (not feeds), relative to the page (or its <base href>)."""
    base_match = BASE.search(html or "")
    base = urljoin(page_url, base_match.group(1)) if base_match else page_url
    hrefs = HREF.findall(html or "")
    for tag in LINK_TAG.findall(html or ""):
        href = LINK_HREF.search(tag)
        if href and LINK_REL.search(tag) and not LINK_TYPE.search(tag):
            hrefs.append(href.group(1))
    urls = (clean_url(href, base) for href in hrefs)
    return list(dict.fromkeys(url for url in urls if url))


def link_texts(html: str, page_url: str) -> dict[str, str]:
    """Text of the links of a page, by URL (the first link with text, or its `title`, wins):
    the headline of a news item, the title of a forum thread... Whitespace is collapsed."""
    import lxml.html
    from lxml import etree

    try:
        root = lxml.html.document_fromstring(html or "<html></html>")
    except (etree.ParserError, ValueError):
        return {}
    base = root.find(".//base")
    base_url = urljoin(page_url, base.get("href") or "") if base is not None else page_url
    texts: dict[str, str] = {}
    for element in root.iter("a", "area"):
        href = element.get("href")
        url = clean_url(href, base_url) if href else None
        if not url or url in texts:
            continue
        text = " ".join(element.text_content().split()) if element.tag == "a" else ""
        text = text or " ".join((element.get("title") or element.get("alt") or "").split())
        if text:
            texts[url] = text[:500]
    return texts


def in_crawl(url: str, options: dict[str, Any]) -> bool:
    """Whether a URL belongs to the crawl of the site, by the rules of the YAML: under the site,
    not a file, inside `sections` (if given), not in `exclude_sections`, matching
    `include_urls` (if given) and no `exclude_urls`."""
    parts = _inside(url, options["url"])
    if parts is None or FILE_EXTENSIONS.search(urlparse(url).path):
        return False
    section = parts[0].lower() if parts else None
    sections = {s.lower() for s in options.get("sections") or []}
    if sections and section not in sections:
        return False
    if section and section in {s.lower() for s in options.get("exclude_sections") or []}:
        return False
    include = options.get("include_urls") or []
    if include and not any(re.search(pattern, url) for pattern in include):
        return False
    return not any(re.search(pattern, url) for pattern in options.get("exclude_urls") or [])


def date_in_url(url: str) -> str | None:
    """The date written in the URL, if any (ISO date): with `since_days`, old pages linked from
    the site are left out without downloading them."""
    match = URL_DATE.search(urlparse(url).path)
    if not match:
        return None
    try:
        return datetime(*map(int, match.groups()), tzinfo=UTC).date().isoformat()
    except ValueError:
        return None


def parse_date(value: str | None) -> datetime | None:
    """A date (2026-10-26, 2026-10-26T07:00:00+01:00, ...Z), as an aware datetime."""
    if not value:
        return None
    try:
        date = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return date if date.tzinfo else date.replace(tzinfo=UTC)


def recent(value: str | None, since: datetime | None) -> bool:
    """True unless the date is known and older than `since`."""
    date = parse_date(value)
    return since is None or date is None or date >= since


def language_ok(language: str | None, languages: list[str] | None) -> bool:
    """True unless the language is known and not one of `languages` (es-ES counts as es)."""
    if not languages or not language:
        return True
    main = re.split(r"[-_]", str(language).strip().lower())[0]
    return main in {lang.lower() for lang in languages}


# --- Sitemaps (optional: `discovery: [links, sitemap]`) ---------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_sitemap(xml: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(child sitemaps, URL entries) of a sitemap or sitemap index. Children: url and lastmod.
    Entries: url, lastmod (the publication date in Google News sitemaps), and title and
    language when the sitemap gives them."""
    try:
        root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError:
        return [], []
    children, entries = [], []
    for node in root:
        values: dict[str, str] = {}
        for child in node.iter():
            text = (child.text or "").strip()
            if text and _local(child.tag) not in values:
                values[_local(child.tag)] = text
        if _local(node.tag) == "sitemap" and values.get("loc"):
            children.append({"url": values["loc"], "lastmod": values.get("lastmod")})
        elif _local(node.tag) == "url" and values.get("loc"):
            entries.append(
                {
                    "url": values["loc"],
                    "lastmod": values.get("publication_date") or values.get("lastmod"),
                    "title": values.get("title"),
                    "language": values.get("language"),
                }
            )
    return children, entries


def sitemap_urls(client: WebClient, site_url: str, configured: list[str] | None) -> list[str]:
    """Sitemaps to read: the ones in the YAML, else those in robots.txt (or the usual places);
    for a site with a path (bbc.com/mundo), only the ones that name it."""
    if configured:
        return list(configured)
    root = f"{urlparse(site_url).scheme}://{urlparse(site_url).netloc}"
    found = [url.strip() for url in client.robots(site_url).site_maps() or []]
    candidates = found or [root + path for path in COMMON_SITEMAPS]
    prefix = _parts(site_url)
    if prefix:
        candidates = [url for url in candidates if prefix[-1].lower() in url.lower()]
    return list(dict.fromkeys(candidates))


def sitemap_text(page: Any) -> str:
    """Text of a sitemap, decompressing it if it comes compressed (.xml.gz)."""
    if page.content and page.content[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(page.content).decode("utf-8", errors="replace")
        except (OSError, EOFError):
            return ""
    return page.text or ""


def from_sitemaps(
    client: WebClient, site_url: str, configured: list[str] | None, since: datetime | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """URL entries of the site's sitemaps (following one level of sitemap indexes: the most
    recently changed children first, skipping those changed before `since`), and the sitemaps
    that could be read."""
    entries: list[dict[str, Any]] = []
    read: list[str] = []
    oldest = datetime.min.replace(tzinfo=UTC)
    for sitemap in sitemap_urls(client, site_url, configured):
        page = client.get(sitemap)
        if not page.ok:
            continue
        children, found = parse_sitemap(sitemap_text(page))
        read.append(sitemap)
        entries.extend({**entry, "found_via": sitemap} for entry in found)
        fresh = [child for child in children if recent(child["lastmod"], since)]
        fresh.sort(key=lambda child: parse_date(child["lastmod"]) or oldest, reverse=True)
        for child in fresh[:MAX_CHILD_SITEMAPS]:
            child_page = client.get(child["url"])
            if child_page.ok:
                read.append(child["url"])
                _, child_entries = parse_sitemap(sitemap_text(child_page))
                entries.extend({**entry, "found_via": child["url"]} for entry in child_entries)
    return entries, read


# --- RSS and Atom feeds (optional: `discovery: [links, rss]`) ---------------------------------

FEED_TYPE = re.compile(r"""\stype\s*=\s*["']?application/(rss|atom)\+xml""", re.IGNORECASE)


def feeds_of(html: str, page_url: str) -> list[str]:
    """Feeds a page announces (<link rel="alternate" type="application/rss+xml" href=...>)."""
    feeds = []
    for tag in LINK_TAG.findall(html or ""):
        href = LINK_HREF.search(tag)
        if href and FEED_TYPE.search(tag) and re.search(r"alternate", tag, re.IGNORECASE):
            url = clean_url(href.group(1), page_url)
            if url:
                feeds.append(url)
    return list(dict.fromkeys(feeds))


def _feed_date(value: str | None) -> str | None:
    """Date of a feed entry as ISO: RSS (Thu, 12 Nov 2026 10:00:00 +0100) or Atom (ISO)."""
    if not value:
        return None
    from email.utils import parsedate_to_datetime

    try:
        date = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, IndexError):
        date = parse_date(value)
    if date is None:
        return None
    return (date if date.tzinfo else date.replace(tzinfo=UTC)).isoformat()


def parse_feed(xml: str | bytes) -> list[dict[str, Any]]:
    """Entries of an RSS 2.0, RSS 1.0 (RDF) or Atom feed: url, title and lastmod (its date)."""
    try:
        root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError:
        return []
    entries = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        values: dict[str, str] = {}
        link = None
        for child in node:
            name, text = _local(child.tag), (child.text or "").strip()
            if name == "link":
                href = child.get("href")  # Atom: <link rel="alternate" href="..."/>
                if href and child.get("rel", "alternate") == "alternate" and link is None:
                    link = href.strip()
                elif text and link is None:
                    link = text
            elif text and name not in values:
                values[name] = text
        link = link or (values.get("guid") if values.get("guid", "").startswith("http") else None)
        if link:
            entries.append(
                {
                    "url": link,
                    "title": " ".join(values.get("title", "").split()) or None,
                    "lastmod": _feed_date(
                        values.get("pubDate")
                        or values.get("published")
                        or values.get("updated")
                        or values.get("date")
                    ),
                }
            )
    return entries


def from_feeds(
    client: WebClient, site_url: str, feeds: list[str]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Entries of the feeds of a site (only feeds of the site itself), and the feeds read."""
    entries: list[dict[str, Any]] = []
    read: list[str] = []
    for feed in dict.fromkeys(urljoin(site_url, feed) for feed in feeds):
        if _host(feed) != _host(site_url):
            continue
        page = client.get(feed)
        if not page.ok:
            continue
        read.append(feed)
        # The bytes, so that the XML says its own encoding (a server may not give it).
        body = page.content if page.content and page.content[:2] != b"\x1f\x8b" else None
        for entry in parse_feed(body or sitemap_text(page)):
            url = clean_url(entry["url"], feed)  # without tracking parameters (utm_*...)
            if url:
                entries.append({**entry, "url": url, "found_via": feed})
    return entries, read


# --- Pages of the same item (pagination) and redirections ------------------------------------

PATH_PAGE = re.compile(r"^(.*?)/page/(\d+)/?$")


def continuation(url: str, params: list[str] | None) -> tuple[str, int]:
    """(first page, page number) of a URL: the same URL without its page number, which is the
    value of one of `params` in the query (showthread.php?t=1&page=3 -> showthread.php?t=1, 3)
    or a /page/N/ at the end of the path; (url, 1) if it has none."""
    parts = urlparse(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    for key, value in query:
        if key in (params or []) and value.isdigit():
            rest = urlencode([(k, v) for k, v in query if k != key])
            return urlunparse(parts._replace(query=rest)), int(value)
    match = PATH_PAGE.match(parts.path)
    if match:
        return urlunparse(parts._replace(path=match.group(1) or "/")), int(match.group(2))
    return url, 1


def same_page(url: str | None, final_url: str | None) -> bool:
    """Whether a page was served at the URL asked for (not redirected elsewhere, e.g. to a login
    notice); http/https and a final slash do not count."""
    if not url or not final_url:
        return True
    return url.rstrip("/").split("://", 1)[-1] == final_url.rstrip("/").split("://", 1)[-1]


def highlighted_links(html: str, page_url: str, css: str) -> list[str]:
    """The links of a highlighted box of a page (`highlights:` in the YAML), in order and without
    repeats: each element found by `css` is a link, or holds one."""
    import lxml.html
    from lxml import etree

    try:
        root = lxml.html.document_fromstring(html or "<html></html>")
    except (etree.ParserError, ValueError):
        return []
    base = root.find(".//base")
    base_url = urljoin(page_url, base.get("href")) if base is not None else page_url
    urls = []
    for element in root.cssselect(css):
        link = element if element.get("href") else next(iter(element.cssselect("a[href]")), None)
        url = clean_url(link.get("href"), base_url) if link is not None else None
        if url:
            urls.append(url)
    return list(dict.fromkeys(urls))
