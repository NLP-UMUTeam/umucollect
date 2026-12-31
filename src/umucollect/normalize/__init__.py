"""
Normalizers: one common format for accounts, posts and comments of every platform.

Each platform module maps the raw fields of its Actor (or API) to the common fields of
`common.account_record`, `common.post_record` and `common.comment_record`; the shared rules are
described in `common.py`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from umucollect.normalize import facebook, instagram, tiktok, twitter, web, youtube

ITEM_NORMALIZERS: dict[str, Callable[[dict[str, Any]], list[dict[str, Any]]]] = {
    "apify/instagram-scraper": instagram.normalize_scraper_item,
    "apify/instagram-comment-scraper": instagram.normalize_comment_scraper_item,
    "apidojo/tweet-scraper": twitter.normalize_tweet,
    "61RPP7dywgiy0JPD0": twitter.normalize_tweet,  # default tweet Actor id of the old code
    "clockworks/tiktok-scraper": tiktok.normalize_video,
    "apify/facebook-pages-scraper": facebook.normalize_page,
    "apify/facebook-posts-scraper": facebook.normalize_post,
    "apify/facebook-comments-scraper": facebook.normalize_comment,
}

LINKED_DATASET_NORMALIZERS: dict[
    tuple[str, str], Callable[[dict[str, Any]], list[dict[str, Any]]]
] = {
    ("clockworks/tiktok-scraper", "commentsDatasetUrl"): tiktok.normalize_comment,
}


# Per Actor, which items of a raw payload belong to what was asked for (the others are dropped
# before normalizing, e.g. ads among the replies of X conversations).
PAYLOAD_ITEM_FILTERS: dict[str, Callable[[dict[str, Any], list[dict[str, Any]]], list]] = {
    "apidojo/tweet-scraper": twitter.requested_items,
    "61RPP7dywgiy0JPD0": twitter.requested_items,
}


class UnsupportedPayload(ValueError):
    """Raised when no normalizer knows the Actor or connector of a raw payload."""


def _batches(payload: dict[str, Any]):
    """(actor_id, items) for both raw layouts: Instagram `runs` and generic `items`."""
    if "runs" in payload:
        for run in payload.get("runs") or []:
            yield run.get("actor_id") or payload.get("actor_id"), run.get("items") or []
    else:
        yield payload.get("actor_id"), payload.get("items") or []


def normalize_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Return account, post and comment records of one raw payload (not yet deduplicated);
    page records for websites."""
    if payload.get("connector") == "web/html":
        return web.normalize_site_payload(payload)

    if payload.get("connector") == "youtube/channel":
        return youtube.normalize_channel_payload(payload)

    if payload.get("platform") == "youtube" and "responses" in payload:
        return youtube.normalize_search_payload(payload)

    records: list[dict[str, Any]] = []
    known = False

    for actor_id, items in _batches(payload):
        normalizer = ITEM_NORMALIZERS.get(actor_id or "")
        if normalizer is None:
            continue

        known = True
        item_filter = PAYLOAD_ITEM_FILTERS.get(actor_id or "")
        if item_filter is not None:
            items = item_filter(payload, items)
        for item in items:
            records.extend(normalizer(item))

        for key, datasets in (payload.get("linked_datasets") or {}).items():
            linked = LINKED_DATASET_NORMALIZERS.get((actor_id, key))
            if linked is None:
                continue
            for dataset in datasets.values():
                for item in dataset.get("items") or []:
                    records.extend(linked(item))

    if not known:
        raise UnsupportedPayload(
            f"No normalizer for actor {payload.get('actor_id')!r} / "
            f"connector {payload.get('connector')!r}"
        )

    return records
