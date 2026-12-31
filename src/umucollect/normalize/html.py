"""
What can be taken out of the HTML of any web page, by name (the names used in the `extract:` block
of a site in the YAML; context/NOTICIAS.md, section 6.3):

- text:      the main text of the page, without menus, headers, footers nor ads (and the
             comments of forums and blogs), with the library trafilatura; it goes to the
             `text_raw` of the page record
- meta:      <title>, <html lang>, <meta name=...> (description, author, keywords...),
             <link rel=canonical>
- opengraph: <meta property="og:*"> and "article:*" (og:type, og:image, article:published_time...)
- twitter:   <meta name="twitter:*">
- jsonld:    the objects of <script type="application/ld+json"> (Schema.org)
- links:     <a href> with their text
- images:    <img> with their alternative text
- headings:  <h1>...<h6>
- dates:     <time datetime>
- feeds:     <link rel=alternate type=application/rss+xml|atom+xml>
- selectors: what the YAML asks for with CSS selectors, by name (`extract.selectors`), e.g.
             mensajes: 'div[id^="post_message_"]' or jsonld: 'script[type="application/ld+json"]'

The rest is read with the HTML parser of Python's standard library, in one pass; nothing depends
on the kind of site. CSS selectors are applied with lxml and cssselect.
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

from umucollect.connectors.web.jsonld import jsonld_objects

EXTRACTORS = (
    "text",
    "meta",
    "opengraph",
    "twitter",
    "jsonld",
    "links",
    "images",
    "headings",
    "dates",
    "feeds",
    "selectors",
)

FEED_TYPES = ("application/rss+xml", "application/atom+xml", "application/feed+json")
SKIP_TEXT = {"script", "style", "noscript", "template", "svg"}


class _Reader(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.lang: str | None = None
        self.title: list[str] = []
        self.meta: dict[str, str] = {}
        self.opengraph: dict[str, str] = {}
        self.twitter: dict[str, str] = {}
        self.canonical: str | None = None
        self.feeds: list[dict[str, str | None]] = []
        self.links: list[dict[str, str]] = []
        self.images: list[dict[str, str | None]] = []
        self.headings: list[dict[str, Any]] = []
        self.dates: list[str] = []
        self._stack: list[str] = []
        self._link: dict[str, Any] | None = None
        self._heading: dict[str, Any] | None = None
        self._in_title = False

    def _url(self, value: str | None) -> str | None:
        return urljoin(self.base_url, value.strip()) if value and value.strip() else None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {key.lower(): (value or "") for key, value in attrs}
        if tag == "base" and a.get("href"):
            self.base_url = urljoin(self.base_url, a["href"])
        elif tag == "html" and a.get("lang"):
            self.lang = a["lang"].strip()
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            self._meta(a)
        elif tag == "link":
            rel = a.get("rel", "").lower().split()
            if "canonical" in rel and not self.canonical:
                self.canonical = self._url(a.get("href"))
            if "alternate" in rel and a.get("type", "").lower() in FEED_TYPES:
                self.feeds.append({"url": self._url(a.get("href")), "title": a.get("title")})
        elif tag == "a" and a.get("href"):
            self._link = {"url": self._url(a["href"]), "text": []}
        elif tag == "img":
            src = a.get("src") or a.get("data-src")
            if src and not src.startswith("data:"):
                self.images.append({"url": self._url(src), "alt": a.get("alt") or None})
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = {"level": int(tag[1]), "text": []}
        elif tag == "time" and a.get("datetime"):
            self.dates.append(a["datetime"].strip())
        if tag not in ("meta", "link", "img", "br", "hr", "input", "base"):
            self._stack.append(tag)

    def _meta(self, a: dict[str, str]) -> None:
        name = (a.get("property") or a.get("name") or "").strip().lower()
        content = a.get("content")
        if not name or content is None:
            return
        content = content.strip()
        if name.startswith(("og:", "article:")):
            key = name.removeprefix("og:")
            if key in ("url", "image", "image:url", "image:secure_url", "video", "audio"):
                content = self._url(content) or content  # addresses, absolute
            self.opengraph.setdefault(key, content)
        elif name.startswith("twitter:"):
            self.twitter.setdefault(name.removeprefix("twitter:"), content)
        else:
            self.meta.setdefault(name, content)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._link is not None:
            text = " ".join("".join(self._link["text"]).split())
            self.links.append({"url": self._link["url"], "text": text})
            self._link = None
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self._heading is not None:
            text = " ".join("".join(self._heading["text"]).split())
            if text:
                self.headings.append({"level": self._heading["level"], "text": text})
            self._heading = None
        if tag in self._stack:
            while self._stack and self._stack.pop() != tag:
                pass

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title.append(data)
        if any(tag in SKIP_TEXT for tag in self._stack):
            return
        if self._link is not None:
            self._link["text"].append(data)
        if self._heading is not None:
            self._heading["text"].append(data)


def main_text(html: str, url: str) -> str | None:
    """Main text of the page (trafilatura), one paragraph per line; None if there is none."""
    import trafilatura

    try:
        text = trafilatura.extract(
            html, url=url, include_comments=True, include_tables=True, output_format="txt"
        )
    except Exception:  # noqa: BLE001 - a page that cannot be read has no text
        return None
    lines = (" ".join(line.split()) for line in (text or "").splitlines())
    return "\n".join(line for line in lines if line) or None


def select(html: str, url: str, selectors: dict[str, Any] | None) -> dict[str, list]:
    """What every CSS selector of the YAML finds in the page, by name: a list with one value
    per element found, in order. A selector is a string (the text of each element) or
    {css, attr} (an attribute, e.g. href; links made absolute) or {css, html: true} (its HTML)."""
    if not selectors:
        return {}
    import lxml.html
    from lxml import etree

    try:
        root = lxml.html.document_fromstring(html or "<html></html>")
    except (etree.ParserError, ValueError):
        return {name: [] for name in selectors}
    found: dict[str, list] = {}
    for name, rule in selectors.items():
        rule = {"css": rule} if isinstance(rule, str) else rule
        values = []
        for element in root.cssselect(rule["css"]):
            if rule.get("attr"):
                value = element.get(rule["attr"])
                if value and rule["attr"] in ("href", "src"):
                    value = urljoin(url, value)
            elif rule.get("html"):
                value = lxml.html.tostring(element, encoding="unicode", with_tail=False)
            else:
                value = " ".join(element.text_content().split())
            if value:
                values.append(value)
        found[name] = values
    return found


def extract(
    html: str, url: str, text: bool = True, selectors: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Every part of the page, by name (EXTRACTORS); `text` False skips the main text (the
    slowest part); `selectors`: the CSS selectors of the YAML."""
    reader = _Reader(url)
    try:
        reader.feed(html or "")
        reader.close()
    except Exception:  # noqa: BLE001, S110 - a broken page gives what could be read
        pass
    meta = dict(reader.meta)
    title = " ".join("".join(reader.title).split())
    if title:
        meta["title"] = title
    if reader.lang:
        meta["lang"] = reader.lang
    if reader.canonical:
        meta["canonical"] = reader.canonical
    return {
        "text": main_text(html, url) if text else None,
        "meta": meta,
        "opengraph": reader.opengraph,
        "twitter": reader.twitter,
        "jsonld": jsonld_objects(html),
        "links": reader.links,
        "images": reader.images,
        "headings": reader.headings,
        "dates": reader.dates,
        "feeds": reader.feeds,
        "selectors": select(html, reader.base_url, selectors),
    }


def wanted(name: str, include: list[str] | None, exclude: list[str] | None) -> bool:
    """Whether the YAML asks for a part: all by default; only `include` if given; minus
    `exclude`."""
    return (not include or name in include) and name not in (exclude or [])


def chosen(parts: dict[str, Any], include: list[str] | None, exclude: list[str] | None) -> dict:
    """The parts the YAML asks for, except `text` (it goes to the page's `text_raw`)."""
    return {
        name: parts[name]
        for name in EXTRACTORS
        if name != "text"
        and wanted(name, include, exclude)
        and not (name == "selectors" and not parts[name])
    }


# --- Items: repeated blocks that are records of their own (forum messages...) ------------------


def _value(element: Any, rule: Any) -> str | None:
    """A value inside an item (config ValueRule, or a CSS string for the text of an element)."""
    import re

    if rule is None:
        return None
    rule = {"css": rule} if isinstance(rule, str) else dict(rule)
    target = element
    if rule.get("css"):
        found = element.cssselect(rule["css"])
        if not found:
            return None
        target = found[0]
    if rule.get("attr"):
        value = target.get(rule["attr"])
    else:
        value = " ".join(target.text_content().split())
    if value and rule.get("pattern"):
        match = re.search(rule["pattern"], value)
        value = match.group(1) if match and match.groups() else (match.group(0) if match else None)
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_date(text: str | None, languages: list[str], timezone: str | None, base: Any) -> Any:
    """A date as a website writes it ("Ayer 20:19", "29-oct-2026 14:11"), in UTC ISO 8601;
    relative ones ("Hoy", "Ayer") from `base` (when the page was downloaded)."""
    if not text:
        return None
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import dateparser

    settings: dict[str, Any] = {"RETURN_AS_TIMEZONE_AWARE": True, "PREFER_DATES_FROM": "past"}
    zone = ZoneInfo(timezone) if timezone else UTC
    settings["TIMEZONE"] = timezone or "UTC"
    if base is not None:
        base = datetime.fromisoformat(base) if isinstance(base, str) else base
        base = base if base.tzinfo else base.replace(tzinfo=UTC)
        settings["RELATIVE_BASE"] = base.astimezone(zone).replace(tzinfo=None)
    parsed = dateparser.parse(
        " ".join(text.split()), languages=languages or None, settings=settings
    )
    return parsed.astimezone(UTC).isoformat() if parsed else None


def _lines(element: Any) -> str | None:
    """Text of an element, keeping its line breaks (<br>, blocks) and collapsing spaces."""
    for br in element.iter("br"):
        br.tail = "\n" + (br.tail or "")
    lines = (" ".join(line.split()) for line in element.text_content().splitlines())
    return "\n".join(line for line in lines if line) or None


def extract_items(html: str, url: str, items: dict[str, Any], fetched_at: Any = None) -> list:
    """The items of a page (`extract.items` of the YAML), in order: id, author, date (written and
    parsed), text without the quotes of other items, the quotes (author, id, text) and the media
    of the item (images and gifs, videos, embedded players and links), without what
    `exclude_media` says is not content (e.g. emoticons) nor what is inside a quote."""
    import copy

    import lxml.html
    from lxml import etree

    try:
        root = lxml.html.document_fromstring(html or "<html></html>")
    except (etree.ParserError, ValueError):
        return []
    base_match = root.find(".//base")
    base_url = urljoin(url, base_match.get("href")) if base_match is not None else url
    result = []
    for position, container in enumerate(root.cssselect(items["selector"]), start=1):
        body = container
        if items.get("text"):
            found = container.cssselect(items["text"])
            if not found:
                continue
            body = found[0]
        body = copy.deepcopy(body)
        quotes = []
        for quote in body.cssselect(items["quote"]) if items.get("quote") else []:
            quotes.append(
                {
                    "author": _value(quote, items.get("quote_author")),
                    "id": _value(quote, items.get("quote_id")),
                    "text": _lines(copy.deepcopy(quote)),
                }
            )
        for quote in body.cssselect(items["quote"]) if items.get("quote") else []:
            if quote.getparent() is not None:
                quote.drop_tree()
        excluded = (
            set(body.cssselect(items["exclude_media"])) if items.get("exclude_media") else set()
        )

        def urls(tag: str, attrs: tuple[str, ...], body=body, excluded=excluded) -> list[str]:
            found = []
            for element in body.iter(tag):
                if element in excluded:
                    continue
                value = next((element.get(a) for a in attrs if element.get(a)), None)
                if value and not value.startswith("data:"):
                    found.append(urljoin(base_url, value.strip()))
            return list(dict.fromkeys(found))

        date_text = _value(container, items.get("date"))
        result.append(
            {
                "id": _value(container, items.get("id") or {"attr": "id"}),
                "position": position,
                "author": _value(container, items.get("author")),
                "date_text": date_text,
                "date": parse_date(
                    date_text, items.get("date_languages") or [], items.get("timezone"), fetched_at
                ),
                "quotes": quotes,
                "images": urls("img", ("src", "data-src")),
                "videos": urls("video", ("src",)) + urls("source", ("src",)),
                "embeds": urls("iframe", ("src", "data-src")),
                "links": urls("a", ("href",)),
                "text": _lines(body),
            }
        )
    return result
