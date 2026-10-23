"""
Accounts block of the project YAML: each account is written once, with its category and its
handle on each platform, and is expanded into the usual sources (profile, posts, comments).

    account_defaults:
      posts: 5                 # latest posts per account and platform
      comments_per_post: 30
    accounts:
      - id: umu
        category: university   # free label, kept in every record (collection.category)
        platforms:
          instagram: umu
          x: UMU
          tiktok: umu
          facebook: universidaddemurcia          # page name or full URL
          youtube: "@UniversidaddeMurcia"        # @handle or full channel URL
        posts: 3               # optional: overrides account_defaults for this account

The backend, the Actor and its input come from the templates below (the same sources as
examples/project.example.bbk.yaml) and links are built from the handles. Any of it can be changed
from the YAML, per `<platform>_<kind>`, without touching this file:

    account_defaults:
      sources:
        instagram_posts: {actor_id: "another/instagram-actor"}
        tiktok_videos: {input: {shouldDownloadVideos: false}}   # merged into the Actor input
        youtube_channel: {max_comments_per_video: 100}          # YouTube: connector options

`umucollect validate <yaml> --show-sources` prints the sources that are generated.

Generated source ids: `<account>_<platform>_<kind>`, e.g. `umu_instagram_posts`. They are added
after the `sources:` of the YAML, so both can be used in the same project. The templates are the
same sources as examples/project.example.bbk.yaml.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

PLATFORMS = ("instagram", "x", "tiktok", "facebook", "youtube")


# Comment sources get a total limit enforced by Apify (`max_results` -> maxItems): Actors that
# return replies as separate results do not limit them (103 comments for `resultsLimit: 5` in a
# test). With replies, room for as many replies as comments; it can be changed per
# <platform>_<kind> in account_defaults.sources.
REPLIES_FACTOR = 2


def max_comment_results(posts: int, comments: int, replies: bool) -> int:
    return posts * comments * (REPLIES_FACTOR if replies else 1)


def since_date(since_days: int) -> str:
    """UTC date `since_days` ago (YYYY-MM-DD), for the date filters of the Actors."""
    return (datetime.now(UTC) - timedelta(days=since_days)).strftime("%Y-%m-%d")


def _with_since(actor_input: dict, key: str, value: Any, since_days: int | None) -> dict:
    return {**actor_input, key: value} if since_days else actor_input


def _url(base: str, handle: str) -> str:
    """Full URL from a handle; a value that is already a URL is kept as it is."""
    if handle.startswith(("http://", "https://")):
        return handle
    return f"{base}/{handle.lstrip('@')}/"


def instagram_sources(
    handle: str,
    posts: int,
    comments: int,
    replies: bool,
    since_days: int | None = None,
    replies_per_post: int = 0,
    replies_since_days: int | None = None,
) -> list[dict]:
    url = _url("https://www.instagram.com", handle)
    actor = {"actor_id": "apify/instagram-scraper", "timeout_seconds": 300}
    sources = [
        {
            "kind": "profile",
            "platform": "instagram",
            "backend": "apify",
            "link": url,
            "options": {
                **actor,
                "input": {"directUrls": [url], "resultsType": "details", "resultsLimit": 1},
            },
        },
        {
            "kind": "posts",
            "platform": "instagram",
            "backend": "apify",
            "link": url,
            "options": {
                **actor,
                "input": _with_since(
                    {"directUrls": [url], "resultsType": "posts", "resultsLimit": posts},
                    "onlyPostsNewerThan",
                    f"{since_days} days",
                    since_days,
                ),
            },
        },
        {
            "kind": "comments",
            "platform": "instagram",
            "backend": "apify",
            "link": url,
            "options": {
                # apify/instagram-scraper returns the newest comments first (checked on a post
                # with 193 comments); apify/instagram-comment-scraper returns other ones (not the
                # newest) and its replies have no limit. Without replies to comments.
                "actor_id": "apify/instagram-scraper",
                "timeout_seconds": 300,
                # resultsLimit applies to each post URL.
                "input": {"resultsType": "comments", "resultsLimit": comments},
                "max_results": posts * comments,
                "inputs_from": {"source": "posts", "field": "url", "input_key": "directUrls"},
            },
        },
    ]
    if replies and replies_per_post:
        # The comments source (newest first) gives no replies on Instagram. This one asks
        # apify/instagram-comment-scraper for the most relevant comments of each post, which
        # bring their replies (separate results with no limit: capped by Apify). Only for the
        # posts of the last `replies_since_days` days: replies come mostly at the beginning.
        sources.append(
            {
                "kind": "replies",
                "platform": "instagram",
                "backend": "apify",
                "link": url,
                "options": {
                    "actor_id": "apify/instagram-comment-scraper",
                    "timeout_seconds": 300,
                    "input": {"resultsLimit": replies_per_post, "includeNestedComments": True},
                    "max_results": posts * replies_per_post * REPLIES_FACTOR,
                    "inputs_from": {
                        "source": "posts",
                        "field": "url",
                        "input_key": "directUrls",
                        **({"since_days": replies_since_days} if replies_since_days else {}),
                    },
                },
            }
        )
    return sources


def x_sources(
    handle: str, posts: int, comments: int, replies: bool, since_days: int | None = None
) -> list[dict]:
    name = handle.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    url = f"https://x.com/{name}"
    actor = {"actor_id": "apidojo/tweet-scraper", "timeout_seconds": 300}
    return [
        {
            # The account's latest tweet, whatever its date: it carries the profile (followers,
            # counts), so the profile is updated even on days without new tweets.
            "kind": "profile",
            "platform": "apify",
            "backend": "actor",
            "link": url,
            "options": {
                **actor,
                "input": {
                    "searchTerms": [f"from:{name} -filter:retweets"],
                    "maxItems": 1,
                    "sort": "Latest",
                },
            },
        },
        {
            "kind": "posts",
            "platform": "apify",
            "backend": "actor",
            "link": url,
            "options": {
                **actor,
                "input": {
                    "searchTerms": [
                        f"from:{name} -filter:retweets"
                        + (f" since:{since_date(since_days)}" if since_days else "")
                    ],
                    "maxItems": posts,
                    "sort": "Latest",
                },
            },
        },
        {
            "kind": "comments",
            "platform": "apify",
            "backend": "actor",
            "link": url,
            "options": {
                **actor,
                # maxItems is the total for all the conversations, not per post.
                "input": {"maxItems": posts * comments, "sort": "Latest"},
                "max_results": posts * comments,
                "inputs_from": {"source": "posts", "field": "id", "input_key": "conversationIds"},
            },
        },
    ]


def tiktok_sources(
    handle: str, posts: int, comments: int, replies: bool, since_days: int | None = None
) -> list[dict]:
    name = handle.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    return [
        {
            # The account's latest video, whatever its date, without comments nor downloads: it
            # carries the profile (followers, likes), updated even on days without new videos.
            "kind": "profile",
            "platform": "apify",
            "backend": "actor",
            "link": f"https://www.tiktok.com/@{name}",
            "options": {
                "actor_id": "clockworks/tiktok-scraper",
                "timeout_seconds": 300,
                "input": {
                    "profiles": [name],
                    "resultsPerPage": 1,
                    "profileScrapeSections": ["videos"],
                    "profileSorting": "latest",
                    "scrapeAdditionalAuthorMeta": True,
                    "commentsPerPost": 0,
                    "shouldDownloadAvatars": True,
                },
            },
        },
        {
            # Videos (with the profile again) and comments in a single call.
            "kind": "videos",
            "platform": "apify",
            "backend": "actor",
            "link": f"https://www.tiktok.com/@{name}",
            "options": {
                "actor_id": "clockworks/tiktok-scraper",
                "timeout_seconds": 300,
                "input": _with_since(
                    {
                        "profiles": [name],
                        "resultsPerPage": posts,
                        "profileScrapeSections": ["videos"],
                        "profileSorting": "latest",
                        "excludePinnedPosts": False,
                        "scrapeAdditionalAuthorMeta": True,
                        "commentsPerPost": comments,
                        "maxRepliesPerComment": 20 if replies else 0,
                        "shouldDownloadVideos": True,
                        "shouldDownloadCovers": True,
                        "shouldDownloadSlideshowImages": True,
                        "shouldDownloadAvatars": True,
                        "downloadSubtitlesOptions": "DOWNLOAD_SUBTITLES",
                    },
                    # Charged filter (a small fee per run). Format: date or "<N> days".
                    "oldestPostDateUnified",
                    f"{since_days} days",
                    since_days,
                ),
            },
        },
    ]


def facebook_sources(
    handle: str, posts: int, comments: int, replies: bool, since_days: int | None = None
) -> list[dict]:
    url = _url("https://www.facebook.com", handle)
    return [
        {
            "kind": "page",
            "platform": "apify",
            "backend": "actor",
            "link": url,
            "options": {
                "actor_id": "apify/facebook-pages-scraper",
                "timeout_seconds": 300,
                "input": {"startUrls": [{"url": url}]},
            },
        },
        {
            "kind": "posts",
            "platform": "apify",
            "backend": "actor",
            "link": url,
            "options": {
                "actor_id": "apify/facebook-posts-scraper",
                "timeout_seconds": 300,
                "input": _with_since(
                    {"startUrls": [{"url": url}], "resultsLimit": posts},
                    "onlyPostsNewerThan",
                    f"{since_days} days",
                    since_days,
                ),
            },
        },
        {
            "kind": "comments",
            "platform": "apify",
            "backend": "actor",
            "link": url,
            "options": {
                "actor_id": "apify/facebook-comments-scraper",
                "timeout_seconds": 300,
                "input": {
                    "resultsLimit": comments,
                    "includeNestedComments": replies,
                    "viewOption": "RECENT_ACTIVITY",  # newest activity first (default: ranked)
                },
                "max_results": max_comment_results(posts, comments, replies),
                "inputs_from": {
                    "source": "posts",
                    "field": "url",
                    "input_key": "startUrls",
                    "as_object": "url",
                },
            },
        },
    ]


def youtube_sources(
    handle: str, posts: int, comments: int, replies: bool, since_days: int | None = None
) -> list[dict]:
    is_url = handle.startswith(("http://", "https://"))
    options: dict[str, Any] = {
        "max_videos": posts,
        "max_comments_per_video": comments,
        "include_replies": replies,
    }
    if not is_url:
        options["handle"] = handle
    if since_days:
        options["published_after"] = since_date(since_days)
    return [
        {
            "kind": "channel",
            "platform": "youtube",
            "backend": "api",
            "connector": "channel",
            "link": handle if is_url else f"https://www.youtube.com/@{handle.lstrip('@')}",
            "options": options,
        },
    ]


TEMPLATES = {
    "instagram": instagram_sources,
    "x": x_sources,
    "tiktok": tiktok_sources,
    "facebook": facebook_sources,
    "youtube": youtube_sources,
}

# `<platform>_<kind>` of every generated source, the keys of account_defaults.sources.
SOURCE_KINDS = tuple(
    f"{platform}_{template['kind']}"
    for platform, build in TEMPLATES.items()
    for template in (
        build("x", 1, 1, True, replies_per_post=1)
        if platform == "instagram"
        else build("x", 1, 1, True)
    )
)


def apply_changes(options: dict, changes: dict) -> dict:
    """Template options with the YAML changes: `input` is merged, other keys are replaced."""
    result = {**options, **{key: value for key, value in changes.items() if key != "input"}}
    if "input" in changes:
        result["input"] = {**(options.get("input") or {}), **changes["input"]}
    return result


def credential_for(provider: str, credentials: list[Any], chosen: str | None) -> str | None:
    """Credential id for a provider: the one in account_defaults, or the only one of that provider."""
    if chosen:
        return chosen
    ids = [credential.id for credential in credentials if credential.provider == provider]
    if len(ids) > 1:
        raise ValueError(
            f"accounts: there are several {provider} credentials ({', '.join(ids)}); "
            f"choose one in account_defaults.credentials.{provider}"
        )
    return ids[0] if ids else None


def expand_accounts(accounts: list[Any], defaults: Any, credentials: list[Any]) -> list[dict]:
    """Source definitions (dicts for SourceConfig) of every account, in order."""
    sources: list[dict] = []

    for account in accounts:
        posts = account.posts if account.posts is not None else defaults.posts
        comments = (
            account.comments_per_post
            if account.comments_per_post is not None
            else defaults.comments_per_post
        )
        replies = account.replies if account.replies is not None else defaults.replies
        since_days = defaults.since_days

        for platform in PLATFORMS:
            handle = account.platforms.get(platform)
            if not handle or platform in defaults.disabled_platforms:
                continue

            provider = "youtube" if platform == "youtube" else "apify"
            credential = credential_for(provider, credentials, defaults.credentials.get(provider))

            extra = (
                {
                    "replies_per_post": defaults.replies_per_post,
                    "replies_since_days": defaults.replies_since_days,
                }
                if platform == "instagram"
                else {}
            )
            for template in TEMPLATES[platform](
                handle, posts, comments, replies, since_days, **extra
            ):
                kind = template.pop("kind")
                prefix = f"{account.id}_{platform}"
                changes = defaults.sources.get(f"{platform}_{kind}")
                if changes:
                    template["options"] = apply_changes(template["options"], changes)
                chain = template["options"].get("inputs_from")
                if chain:
                    chain["source"] = f"{prefix}_{chain['source']}"
                sources.append(
                    {
                        **template,
                        "id": f"{prefix}_{kind}",
                        "credential": credential,
                        "account": account.id,
                        "category": account.category,
                        # None: the project's default schedule.
                        "schedule": defaults.schedule_by_platform.get(platform),
                    }
                )

    return sources
