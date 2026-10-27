"""
Which fields of the normalized records are kept, as configured in the `normalization:` block of the
project YAML. The raw data always keeps everything; this only shapes `normalized/` and the
database.

    normalization:
      profile: standard        # minimal | standard (default) | full
      keep_raw: false          # optional: overrides the profile
      keep_extra: true         # optional: overrides the profile
      fields:                  # optional, per record type: account, post, comment
        post:    {add: [hashtags, location], exclude: [metrics.saves]}
        comment: {include: [text_raw, likes, author_handle, created_at]}

Profiles:
- `full`: every common field, `extra` (platform-specific fields) and `raw` (the original item).
- `standard`: every common field and `extra`, without `raw` (it is already in raw/).
- `minimal`: the fields used by statistics and exports (text, dates, author, main metrics,
  media links), without `extra` nor `raw`.

Rules, applied in this order:
1. `include` (whitelist): keep only these fields (plus the core), ignoring the profile;
   otherwise, the fields of the profile.
2. `add`: add these fields to the profile (e.g. `minimal` plus `hashtags`).
3. `keep_raw` / `keep_extra`, if set, add or remove `raw` / `extra`.
4. `exclude` (blacklist): remove these fields.

Fields can be dotted paths inside dict fields (`metrics.likes`, `extra.isPinned`). The core
fields (ids, links between records, `collection`) are always kept: deduplication, indexing and
linking comments to their posts need them.
"""

from __future__ import annotations

import copy
from typing import Any

from umucollect.normalize.common import (
    account_record,
    comment_record,
    page_record,
    post_record,
)

RECORD_TYPES = ("account", "post", "comment", "page")

# Every common field of each record type (plus `collection`, added by the pipeline).
ALL_FIELDS: dict[str, tuple[str, ...]] = {
    "account": (*account_record("x"), "collection"),
    "post": (*post_record("x"), "collection"),
    "comment": (*comment_record("x"), "collection"),
    "page": (*page_record(), "collection"),
}

CORE_FIELDS: dict[str, frozenset[str]] = {
    "account": frozenset({"id", "record_type", "platform", "account_id", "collection"}),
    # `url` links Instagram/Facebook comments (which only know the post URL) to their post.
    "post": frozenset({"id", "record_type", "platform", "post_id", "url", "collection"}),
    "comment": frozenset(
        {
            "id",
            "record_type",
            "platform",
            "comment_id",
            "post_id",
            "post_url",
            "parent_comment_id",
            "depth",
            "collection",
        }
    ),
    "page": frozenset({"id", "record_type", "platform", "page_id", "url", "collection"}),
}

MINIMAL_FIELDS: dict[str, frozenset[str]] = {
    "account": frozenset(
        {
            "url",
            "handle",
            "display_name",
            "followers",
            "following",
            "posts_count",
            "total_likes",
            "total_views",
            "created_at",
            "media_refs",
        }
    ),
    "post": frozenset(
        {
            "author_id",
            "author_handle",
            "created_at",
            "title",
            "text_raw",
            "post_type",
            "metrics",
            "media_refs",
        }
    ),
    "comment": frozenset(
        {
            "url",
            "author_id",
            "author_handle",
            "created_at",
            "text_raw",
            "likes",
            "replies_count",
            # Thread: needed to read a text with what it answers.
            "root_comment_id",
            "parent_missing",
            "reply_to_handle",
            "is_creator",
            "context_id",
        }
    ),
    "page": frozenset(
        {
            "site",
            "section",
            "page_type",
            "title",
            "description",
            "text_raw",
            "authors",
            "created_at",
            "lang",
            "image",
            "media_refs",
        }
    ),
}

# Fields that hold a dict, so dotted paths inside them are accepted.
DICT_FIELDS = frozenset({"metrics", "extra", "raw", "location", "music", "collection", "extracted"})


def check_field(record_type: str, path: str) -> None:
    """Raise ValueError if `path` is not a field of `record_type` (dotted: inside a dict field)."""
    top, _, rest = path.partition(".")
    if top not in ALL_FIELDS[record_type]:
        raise ValueError(
            f"normalization.fields.{record_type}: unknown field {path!r}. "
            f"Fields: {', '.join(sorted(ALL_FIELDS[record_type]))}"
        )
    if rest and top not in DICT_FIELDS:
        raise ValueError(
            f"normalization.fields.{record_type}: {top!r} is not a dict field, so {path!r} "
            f"is not valid (dotted paths work in {', '.join(sorted(DICT_FIELDS))})"
        )


def check_not_core(record_type: str, path: str) -> None:
    if path in CORE_FIELDS[record_type]:
        raise ValueError(
            f"normalization.fields.{record_type}: {path!r} cannot be excluded, it is always kept "
            f"(needed to deduplicate, index and link records)"
        )


def _copy_path(source: dict[str, Any], target: dict[str, Any], path: str) -> None:
    """Copy `path` (possibly dotted) from source into target, creating parent dicts."""
    parts = path.split(".")
    value: Any = source
    for part in parts:
        if not isinstance(value, dict) or part not in value:
            return
        value = value[part]

    node = target
    for part in parts[:-1]:
        existing = node.get(part)
        if not isinstance(existing, dict):
            existing = {}
            node[part] = existing
        node = existing
    node[parts[-1]] = copy.deepcopy(value)


def _remove_path(record: dict[str, Any], path: str) -> None:
    parts = path.split(".")
    node: Any = record
    for part in parts[:-1]:
        if not isinstance(node, dict) or not isinstance(node.get(part), dict):
            return
        node = node[part]
    if isinstance(node, dict):
        node.pop(parts[-1], None)


def apply_field_policy(record: dict[str, Any], normalization: Any) -> dict[str, Any]:
    """Return the record with only the fields the normalization config asks for."""
    record_type = record["record_type"]
    core = CORE_FIELDS[record_type]
    rule = (normalization.fields or {}).get(record_type)
    profile = normalization.profile

    if rule is not None and rule.include:
        result = {key: record[key] for key in core if key in record}
        for path in rule.include:
            _copy_path(record, result, path)
    else:
        if profile == "minimal":
            keep = core | MINIMAL_FIELDS[record_type]
            result = {key: value for key, value in record.items() if key in keep}
        else:
            result = dict(record)
        if profile != "full":
            result.pop("raw", None)

    if rule is not None and rule.add:
        for path in rule.add:
            _copy_path(record, result, path)

    if normalization.keep_raw is True and "raw" in record:
        result["raw"] = record["raw"]
    elif normalization.keep_raw is False:
        result.pop("raw", None)

    if normalization.keep_extra is True and "extra" in record:
        result["extra"] = record["extra"]
    elif normalization.keep_extra is False:
        result.pop("extra", None)

    if rule is not None and rule.exclude:
        result = copy.deepcopy(result)
        for path in rule.exclude:
            _remove_path(result, path)

    return result
