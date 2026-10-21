"""
Queries block of the project YAML: posts found by search terms or hashtags on each platform,
expanded into one search source per platform (and its comments, if asked).

    queries:
      - id: q29n
        terms: ["#29N"]          # hashtags or words; several terms are searched together
        category: elections      # free label, kept in every record (collection.category)
        platforms: [x, tiktok, instagram, youtube]   # default: all four
        posts: 20                # posts per platform on every run (default 20)
        comments_per_post: 0     # comments of each post found (default 0: none)
        since_days: 1            # only posts of the last N days (default 1)
        language: es             # optional: X (lang:) and YouTube (relevanceLanguage)

Generated source ids: `<query>_<platform>_search` (and `<query>_<platform>_comments`). Every
record keeps the query in `collection.query`. Newest first on every platform (checked with
#29N on 2026-10-20):
- X: advanced search (`since:`, `lang:`), `Latest`.
- TikTok: video search `LATEST` with the terms without `#` (with `#` it returns nothing; the
  hashtag feed returns old and unrelated videos).
- Instagram: the hashtag page of each term (`/explore/tags/<term>/`, newest first); its search
  box is fuzzy (`#29N` found `#boxbraids`). Words with spaces are joined into one hashtag.
- YouTube: search `order: date`, plus statistics and comments of every video found.
Facebook is not supported yet: the Actors we use cannot search.

`umucollect validate <yaml> --show-sources` prints the generated sources.
"""

from __future__ import annotations

from typing import Any

from umucollect.config.accounts import since_date

QUERY_PLATFORMS = ("x", "tiktok", "instagram", "youtube")


def _tiktok_date_filter(since_days: int | None) -> str:
    if not since_days:
        return "ALL_TIME"
    if since_days <= 1:
        return "PAST_24_HOURS"
    if since_days <= 7:
        return "PAST_WEEK"
    if since_days <= 30:
        return "PAST_MONTH"
    return "ALL_TIME"


def _tag(term: str) -> str:
    return term.strip().lstrip("#").replace(" ", "").lower()


def x_search(query: Any) -> list[dict]:
    since = f" since:{since_date(query.since_days)}" if query.since_days else ""
    lang = f" lang:{query.language}" if query.language else ""
    actor = {"actor_id": "apidojo/tweet-scraper", "timeout_seconds": 600}
    sources = [
        {
            "kind": "search",
            "platform": "apify",
            "backend": "actor",
            "options": {
                **actor,
                "input": {
                    "searchTerms": [f"{term}{since}{lang}" for term in query.terms],
                    "maxItems": query.posts,
                    "sort": "Latest",
                    "includeSearchTerms": True,
                },
                "max_results": query.posts,
            },
        }
    ]
    if query.comments_per_post:
        total = query.posts * query.comments_per_post
        sources.append(
            {
                "kind": "comments",
                "platform": "apify",
                "backend": "actor",
                "options": {
                    **actor,
                    "input": {"maxItems": total, "sort": "Latest"},
                    "max_results": total,
                    "inputs_from": {
                        "source": "search",
                        "field": "id",
                        "input_key": "conversationIds",
                    },
                },
            }
        )
    return sources


def tiktok_search(query: Any) -> list[dict]:
    return [
        {
            "kind": "search",
            "platform": "apify",
            "backend": "actor",
            "options": {
                "actor_id": "clockworks/tiktok-scraper",
                "timeout_seconds": 600,
                "input": {
                    "searchQueries": [term.lstrip("#") for term in query.terms],
                    "searchSection": "/video",
                    # Charged filters (a small fee per run).
                    "videoSearchSorting": "LATEST",
                    "videoSearchDateFilter": _tiktok_date_filter(query.since_days),
                    "resultsPerPage": query.posts,
                    "commentsPerPost": query.comments_per_post,
                    "shouldDownloadVideos": True,
                    "shouldDownloadCovers": True,
                    "shouldDownloadSlideshowImages": True,
                    "downloadSubtitlesOptions": "DOWNLOAD_SUBTITLES",
                },
            },
        }
    ]


def instagram_search(query: Any) -> list[dict]:
    urls = [f"https://www.instagram.com/explore/tags/{_tag(term)}/" for term in query.terms]
    actor_input: dict[str, Any] = {
        "directUrls": urls,
        "resultsType": "posts",
        "resultsLimit": query.posts,  # per hashtag
    }
    if query.since_days:
        actor_input["onlyPostsNewerThan"] = f"{query.since_days} days"
    sources = [
        {
            "kind": "search",
            "platform": "instagram",
            "backend": "apify",
            "options": {
                "actor_id": "apify/instagram-scraper",
                "timeout_seconds": 600,
                "input": actor_input,
                "max_results": query.posts * len(urls),
            },
        }
    ]
    if query.comments_per_post:
        sources.append(
            {
                "kind": "comments",
                "platform": "instagram",
                "backend": "apify",
                "options": {
                    # Newest comments first (see config/accounts.py).
                    "actor_id": "apify/instagram-scraper",
                    "timeout_seconds": 600,
                    "input": {"resultsType": "comments", "resultsLimit": query.comments_per_post},
                    "max_results": query.posts * len(urls) * query.comments_per_post,
                    "inputs_from": {"source": "search", "field": "url", "input_key": "directUrls"},
                },
            }
        )
    return sources


def youtube_search(query: Any) -> list[dict]:
    options: dict[str, Any] = {
        "queries": list(query.terms),
        "max_results": query.posts,
        "order": "date",
        # Statistics (views, likes, comments) of every video found, and their comments.
        "details": True,
        "max_comments_per_video": query.comments_per_post,
    }
    if query.since_days:
        options["published_after"] = since_date(query.since_days)
    if query.language:
        options["language"] = query.language
    return [
        {
            "kind": "search",
            "platform": "youtube",
            "backend": "api",
            "options": options,
        }
    ]


TEMPLATES = {
    "x": x_search,
    "tiktok": tiktok_search,
    "instagram": instagram_search,
    "youtube": youtube_search,
}


def expand_queries(queries: list[Any], credential_for) -> list[dict]:
    """Source definitions (dicts for SourceConfig) of every query, in order."""
    sources: list[dict] = []

    for query in queries:
        for platform in query.platforms or QUERY_PLATFORMS:
            provider = "youtube" if platform == "youtube" else "apify"
            prefix = f"{query.id}_{platform}"
            for template in TEMPLATES[platform](query):
                kind = template.pop("kind")
                chain = template["options"].get("inputs_from")
                if chain:
                    chain["source"] = f"{prefix}_{chain['source']}"
                sources.append(
                    {
                        **template,
                        "id": f"{prefix}_{kind}",
                        "credential": credential_for(provider),
                        "category": query.category,
                        "query": " | ".join(query.terms),
                        "schedule": query.schedule,
                    }
                )

    return sources
