"""
Shared rules for the normalizers.

- `0`, `false` and `""` are kept; `None` (null) only when the platform does not give the value.
- Hidden or negative counters (e.g. -1) become None.
- Counters given as text (YouTube: "1750") become numbers.
- Dates are converted to ISO 8601 in UTC.
- Every raw key that is not mapped to a common field goes to `extra`, so nothing is hidden only
  in `raw`; `raw` keeps the original item.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any


class Picker:
    """Read fields from a raw item and remember which top-level keys were used."""

    def __init__(self, item: dict[str, Any]):
        self.item = item
        self.used: set[str] = set()

    def get(self, key: str, default: Any = None) -> Any:
        self.used.add(key)
        return self.item.get(key, default)

    def first(self, *keys: str) -> Any:
        """First value that is not None among several possible keys."""
        for key in keys:
            value = self.get(key)
            if value is not None:
                return value

        return None

    def use(self, *keys: str) -> None:
        """Mark keys as consumed without reading them (e.g. read through another field)."""
        self.used.update(keys)

    def extra(self) -> dict[str, Any]:
        return {key: value for key, value in self.item.items() if key not in self.used}


def first_present(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value

    return None


def to_count(value: Any) -> int | None:
    """Counter value: keeps 0, converts numeric text, hidden/negative/invalid -> None."""
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, str):
        value = value.strip().replace(",", "")
        if not re.fullmatch(r"-?\d+", value):
            return None
        value = int(value)

    if isinstance(value, float):
        value = int(value)

    if not isinstance(value, int) or value < 0:
        return None

    return value


def to_bool(value: Any) -> bool | None:
    if value is None:
        return None

    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}

    return bool(value)


_TWITTER_DATE = "%a %b %d %H:%M:%S %z %Y"


def to_utc(value: Any) -> str | None:
    """Convert the date formats seen in the raw data to ISO 8601 UTC.

    Supported: ISO 8601 ("2026-09-29T08:20:27.000Z"), epoch seconds or milliseconds,
    X/Twitter ("Sun Jul 12 19:08:03 +0000 2026"). A date without time ("June 5, 2009",
    Facebook page creation) is returned as "2009-06-05". Anything else -> None.
    """
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1e12 else value
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat()

    if not isinstance(value, str) or not value.strip():
        return None

    text = value.strip()

    if re.fullmatch(r"\d{9,13}", text):
        return to_utc(int(text))

    try:
        parsed = datetime.fromisoformat(text)  # Python 3.11+ accepts the "Z" suffix
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).isoformat()
    except ValueError:
        pass

    try:
        return datetime.strptime(text, _TWITTER_DATE).astimezone(UTC).isoformat()
    except ValueError:
        pass

    for date_format in ("%B %d, %Y", "%d %B %Y"):
        try:
            # Date without time or zone (Facebook page creation): keep only the date.
            return datetime.strptime(text, date_format).replace(tzinfo=UTC).date().isoformat()
        except ValueError:
            pass

    return None


def iso_duration_seconds(value: Any) -> float | None:
    """ISO 8601 duration ("PT1H2M3S", YouTube) -> seconds."""
    if not isinstance(value, str):
        return None

    match = re.fullmatch(
        r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?",
        value.strip(),
    )
    if not match:
        return None

    days, hours, minutes, seconds = (float(part) if part else 0.0 for part in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def to_seconds(value: Any, *, unit: str = "s") -> float | None:
    if value is None or isinstance(value, bool):
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return number / 1000 if unit == "ms" else number


HASHTAG_PATTERN = re.compile(r"#(\w+)", re.UNICODE)
MENTION_PATTERN = re.compile(r"(?<![\w.])@([A-Za-z0-9_](?:[A-Za-z0-9_.]*[A-Za-z0-9_])?)")
URL_PATTERN = re.compile(r"https?://\S+")


def hashtags_in(text: str | None) -> list[str]:
    return HASHTAG_PATTERN.findall(text or "")


def mentions_in(text: str | None) -> list[str]:
    return MENTION_PATTERN.findall(text or "")


def clean_mentions(mentions: list[Any] | None) -> list[str] | None:
    """Mentioned accounts without "@", without repeats (in order) and never TikTok-style
    emoticons ("[...]"); None stays None (the platform does not give them)."""
    if mentions is None:
        return None
    names = (str(name).strip().lstrip("@").strip() for name in mentions if name)
    return list(dict.fromkeys(name for name in names if name and not name.startswith("[")))


def co_authors(names: list[Any] | None, author: str | None) -> list[str] | None:
    """Collaborators of a post without its own author (Facebook lists the page itself)."""
    cleaned = clean_mentions(names)
    if cleaned is None:
        return None
    own = (author or "").lstrip("@").lower()
    return [name for name in cleaned if name.lower() != own]


def urls_in(text: str | None) -> list[str]:
    return [url.rstrip(".,)") for url in URL_PATTERN.findall(text or "")]


def record_id(platform: str, record_type: str, native_id: Any) -> str:
    return f"{platform}:{record_type}:{native_id}"


def account_record(platform: str, **fields: Any) -> dict[str, Any]:
    base = {
        "record_type": "account",
        "platform": platform,
        "account_id": None,
        "url": None,
        "handle": None,
        "display_name": None,
        "bio": None,
        "links": None,
        "followers": None,
        "following": None,
        "posts_count": None,
        "total_likes": None,
        "total_views": None,
        "talking_about": None,
        "created_at": None,
        "verified": None,
        "category": None,
        "location": None,
        "contact_email": None,
        "is_private": None,
        "media_refs": [],
        "extra": {},
        "raw": None,
    }
    base.update(fields)
    base["id"] = record_id(platform, "account", base["account_id"])
    return base


def post_record(platform: str, **fields: Any) -> dict[str, Any]:
    base = {
        "record_type": "post",
        "platform": platform,
        "post_id": None,
        "url": None,
        "author_id": None,
        "author_handle": None,
        "created_at": None,
        "title": None,
        "text_raw": None,
        "lang": None,
        "post_type": None,
        "is_pinned": None,
        "is_short": None,
        "hashtags": None,
        "mentions": None,
        # Platform emoticons written as text, e.g. TikTok's "[Conmovedor]" (kept in text_raw too).
        "emotes": None,
        "urls": None,
        "tagged_users": None,
        # Co-authors of the post (Instagram collaborations, Facebook collaborators).
        "collaborators": None,
        "location": None,
        "music": None,
        "is_paid": None,
        "duration_s": None,
        "comments_disabled": None,
        "metrics": {},
        "media_refs": [],
        "extra": {},
        "raw": None,
    }
    base.update(fields)
    base["id"] = record_id(platform, "post", base["post_id"])
    return base


def comment_record(platform: str, **fields: Any) -> dict[str, Any]:
    base = {
        "record_type": "comment",
        "platform": platform,
        "comment_id": None,
        "post_id": None,
        "post_url": None,
        "parent_comment_id": None,
        "depth": None,
        "url": None,
        "author_id": None,
        "author_handle": None,
        "author_name": None,
        "author_verified": None,
        "created_at": None,
        "edited_at": None,
        "text_raw": None,
        "likes": None,
        "replies_count": None,
        "liked_by_creator": None,
        "is_pinned": None,
        "mentions": None,
        "emotes": None,
        # Thread (normalize/thread.py, filled in pipeline/normalize.py).
        "root_comment_id": None,
        "parent_missing": None,
        "reply_to_handle": None,
        "is_creator": None,
        "context_id": None,
        "media_refs": [],
        "extra": {},
        "raw": None,
    }
    base.update(fields)
    base["id"] = record_id(platform, "comment", base["comment_id"])
    return base


def page_record(**fields: Any) -> dict[str, Any]:
    """Any web page saved by the crawler (normalize/web.py): the common fields of every page and
    the parts of its HTML asked for in the YAML (`extracted`). `created_at` is its publication
    date, when the page gives one."""
    base = {
        "record_type": "page",
        "platform": "web",
        "page_id": None,
        "url": None,
        "final_url": None,
        "canonical_url": None,
        # Served from another URL (e.g. a "registered users only" notice instead of a thread).
        "redirected": None,
        # Pages of the same item (a forum thread): its first page and this page's number.
        "part_of": None,
        "page_number": None,
        "site": None,
        "site_name": None,
        "section": None,
        "url_section": None,
        "depth": None,
        "found_via": None,
        "http_status": None,
        "fetched_at": None,
        "page_type": None,
        "types": None,
        "title": None,
        "description": None,
        "text_raw": None,
        "authors": None,
        "created_at": None,
        "modified_at": None,
        "lang": None,
        "keywords": None,
        "image": None,
        "extracted": {},
        "media_refs": [],
        "extra": {},
        "raw": None,
    }
    base.update(fields)
    base["id"] = record_id("web", "page", base["page_id"])
    return base
