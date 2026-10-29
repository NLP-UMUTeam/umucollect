"""
Websites (`sites:`, kind web): the pages saved by the crawler (connectors/web/) -> `page` records,
one per downloaded page of any site (news, forums, recipes...): the common fields of every page,
taken from what its HTML gives (normalize/html.py), and the parts of the HTML asked for in the
YAML (`extract:`) in `extracted` (context/NOTICIAS.md, section 6).

- `page_type`: what the page says it is: the Schema.org type of its main JSON-LD object
  (NewsArticle, Recipe, DiscussionForumPosting...), else its og:type; None if it says nothing.
- `section`: the section the page says it belongs to: `articleSection` of its main JSON-LD
  object, else the last step of its breadcrumb (BreadcrumbList) before the page itself, else the
  first part of the URL path (abc.es/economia/... -> economia), which is also kept apart in
  `url_section`. E.g. a forum thread (`showthread.php?t=...`, no section in its URL) says its
  subforum: "General".
- `title`, `description`, `created_at` (publication date), `authors`, `image`...: from the main
  JSON-LD object, the og:* tags or the <meta> tags, the first one that gives it.

The crawler keeps the HTML of every page in raw/<source>/<run_id>/; the pipeline gives that
folder as `raw_dir`.
"""

from __future__ import annotations

import gzip
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from umucollect.connectors.web.discover import date_in_url
from umucollect.connectors.web.jsonld import types_of
from umucollect.normalize.common import page_record, to_utc
from umucollect.normalize.html import chosen, extract, wanted

# Schema.org types that describe the site or the page's frame, not its content: the main object
# of a page is the first JSON-LD object of another type.
FRAME_TYPES = frozenset(
    {
        "WebSite",
        "WebPage",
        "CollectionPage",
        "ItemPage",
        "SearchResultsPage",
        "Organization",
        "NewsMediaOrganization",
        "Corporation",
        "LocalBusiness",
        "Brand",
        "BreadcrumbList",
        "ListItem",
        "ItemList",
        "SiteNavigationElement",
        "WPHeader",
        "WPFooter",
        "WPSideBar",
        "SearchAction",
        "EntryPoint",
        "ImageObject",
        "Person",
    }
)


def main_object(objects: list[dict[str, Any]], urls: list[str | None]) -> dict[str, Any] | None:
    """The JSON-LD object of the page's content: the one that says it is the main entity of
    this page (mainEntityOfPage / url / @id), else the first one that is not about the frame."""
    content = [obj for obj in objects if not set(types_of(obj)) <= FRAME_TYPES]
    wanted = {url.rstrip("/") for url in urls if url}
    for obj in content:
        page = obj.get("mainEntityOfPage")
        ids = [page.get("@id") if isinstance(page, dict) else page, obj.get("url"), obj.get("@id")]
        if any(isinstance(i, str) and i.rstrip("/") in wanted for i in ids):
            return obj
    return content[0] if content else None


def saved_pages(payload: dict[str, Any]) -> Iterator[tuple[dict[str, Any], str]]:
    """(page, html) of every page saved in a raw payload of the crawler."""
    raw_dir = Path(payload.get("raw_dir") or ".")
    for page in payload.get("pages") or []:
        if page.get("status") == "downloaded" and page.get("html_file"):
            path = raw_dir / page["html_file"]
            if path.exists():
                with gzip.open(path, "rt", encoding="utf-8") as handle:
                    yield page, handle.read()


def main_images(
    parts: dict[str, Any], main: dict[str, Any] | None, base_url: str = ""
) -> list[str]:
    """Images of the page's own content (not logos nor other pages): those of its main JSON-LD
    object; without them, its og:image, unless the page says it is the site itself
    (og:type website, as home pages and sections do)."""
    if main is not None and images_of(main.get("image")):
        return [urljoin(base_url, url) for url in images_of(main.get("image"))]
    og = parts["opengraph"]
    if og.get("image") and og.get("type", "").lower() not in ("", "website"):
        return [og["image"]]
    return []


def images_of(value: Any) -> list[str]:
    """URLs of the images of a JSON-LD `image` (a string, an ImageObject or a list of them)."""
    items = value if isinstance(value, list) else [value]
    urls = []
    for item in items:
        if isinstance(item, dict):
            item = item.get("url") or item.get("contentUrl")
        if isinstance(item, str) and item.strip():
            urls.append(item.strip())
    return list(dict.fromkeys(urls))


def _names(value: Any) -> list[str] | None:
    """Names of authors or places: a string, an object with `name`, or a list of them."""
    if value is None:
        return None
    items = value if isinstance(value, list) else [value]
    names = []
    for item in items:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return list(dict.fromkeys(names)) or None


def _keywords(value: Any) -> list[str] | None:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return None
    words = [str(word).strip() for word in value if str(word).strip()]
    return list(dict.fromkeys(words)) or None


def _language(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("alternateName") or value.get("name")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def breadcrumb_section(objects: list[dict[str, Any]], urls: list[str | None]) -> str | None:
    """Name of the last step of the page's breadcrumb (JSON-LD BreadcrumbList) that is not the
    page itself: Inicio > España > Madrid > (this page) -> Madrid."""
    own = {url.rstrip("/") for url in urls if url}
    for obj in objects:
        if "BreadcrumbList" not in types_of(obj):
            continue
        steps = obj.get("itemListElement") or []
        steps = sorted(
            (step for step in steps if isinstance(step, dict)),
            key=lambda step: step.get("position") or 0,
        )
        for step in reversed(steps):
            item = step.get("item")
            url = item.get("@id") or item.get("url") if isinstance(item, dict) else item
            name = step.get("name") or (item.get("name") if isinstance(item, dict) else None)
            if isinstance(url, str) and url.rstrip("/") in own:
                continue
            if _text(name):
                return _text(name)
    return None


def _section(value: Any) -> str | None:
    """articleSection: a string or a list (the first one)."""
    if isinstance(value, list):
        value = value[0] if value else None
    return _text(value)


def _first(*values: Any) -> Any:
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return None


def normalize_page(page: dict[str, Any], html: str, payload: dict[str, Any]) -> dict[str, Any]:
    """One `page` record from the saved HTML of a downloaded page."""
    url = page["url"]
    options = payload.get("options") or {}
    extract_options = options.get("extract") or {}
    include, exclude = extract_options.get("include"), extract_options.get("exclude")
    parts = extract(
        html,
        page.get("final_url") or url,
        text=wanted("text", include, exclude),
        selectors=extract_options.get("selectors"),
    )
    meta, og = parts["meta"], parts["opengraph"]
    main = main_object(parts["jsonld"], [url, page.get("final_url"), meta.get("canonical")])
    main = main or {}
    types = list(dict.fromkeys(t for obj in parts["jsonld"] for t in types_of(obj)))
    return page_record(
        page_id=page.get("page_id"),
        url=url,
        final_url=page.get("final_url"),
        canonical_url=meta.get("canonical") or og.get("url"),
        site=payload.get("site"),
        site_name=payload.get("site_name"),
        section=_first(
            _section(main.get("articleSection")),
            breadcrumb_section(
                parts["jsonld"], [url, page.get("final_url"), meta.get("canonical")]
            ),
            page.get("section"),
        ),
        url_section=page.get("section"),
        depth=page.get("depth"),
        found_via=page.get("found_via"),
        http_status=page.get("http_status"),
        fetched_at=page.get("fetched_at"),
        page_type=(types_of(main) or [None])[0] if main else (og.get("type") or None),
        types=types or None,
        title=_first(
            og.get("title"), _text(main.get("headline")), _text(main.get("name")), meta.get("title")
        ),
        description=_first(
            meta.get("description"), og.get("description"), _text(main.get("description"))
        ),
        # The whole text the site gives in its JSON-LD, else the main text of the HTML.
        text_raw=_first(_text(main.get("articleBody")), _text(main.get("text")), parts["text"]),
        authors=_first(
            _names(main.get("author")), _names(meta.get("author")), _names(og.get("article:author"))
        ),
        created_at=to_utc(
            _first(
                main.get("datePublished"),
                og.get("article:published_time"),
                (parts["dates"] or [None])[0],
                date_in_url(url),
            )
        ),
        modified_at=to_utc(_first(main.get("dateModified"), og.get("article:modified_time"))),
        lang=_first(meta.get("lang"), _language(main.get("inLanguage")), og.get("locale")),
        keywords=_first(_keywords(main.get("keywords")), _keywords(meta.get("keywords"))),
        image=(main_images(parts, main or None, page.get("final_url") or url) or [None])[0],
        extracted=chosen(parts, include, exclude),
    )


def normalize_site_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """A `page` record for every downloaded page of one raw payload of the crawler."""
    return [normalize_page(page, html, payload) for page, html in saved_pages(payload)]
