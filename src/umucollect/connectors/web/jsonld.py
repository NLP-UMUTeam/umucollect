"""JSON-LD (Schema.org) of a web page: the `<script type="application/ld+json">` blocks that many
websites add for search engines, saying what the page is (NewsArticle, Recipe,
DiscussionForumPosting...) and its title, text, date, author..."""

from __future__ import annotations

import json
import re
from typing import Any

SCRIPT = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)


def _load(block: str) -> Any:
    text = block.strip()
    text = re.sub(r"^<!\[CDATA\[|\]\]>$", "", text).strip()  # some sites wrap it in CDATA
    try:
        return json.loads(text, strict=False)  # strict=False: raw newlines inside strings
    except json.JSONDecodeError:
        return None


def _flatten(value: Any) -> list[dict[str, Any]]:
    """Every object of a JSON-LD value: lists and `@graph` are opened."""
    if isinstance(value, list):
        return [obj for item in value for obj in _flatten(item)]
    if isinstance(value, dict):
        if "@graph" in value:
            return _flatten(value["@graph"])
        return [value]
    return []


def jsonld_objects(html: str) -> list[dict[str, Any]]:
    """All JSON-LD objects of a page, in order (invalid blocks are skipped)."""
    objects: list[dict[str, Any]] = []
    for block in SCRIPT.findall(html or ""):
        objects.extend(_flatten(_load(block)))
    return objects


def types_of(obj: dict[str, Any]) -> list[str]:
    value = obj.get("@type")
    values = value if isinstance(value, list) else [value]
    # "https://schema.org/NewsArticle" and "schema:NewsArticle" are NewsArticle too.
    return [re.split(r"[/:]", str(v))[-1] for v in values if v]

