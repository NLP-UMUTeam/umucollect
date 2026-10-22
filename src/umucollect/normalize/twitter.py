"""X/Twitter: apidojo/tweet-scraper (tweets of an account and replies by conversationIds)."""

from __future__ import annotations

from typing import Any

from umucollect.normalize.common import (
    Picker,
    account_record,
    clean_mentions,
    comment_record,
    post_record,
    to_bool,
    to_count,
    to_utc,
    urls_in,
)

PLATFORM = "twitter"


def normalize_author(author: dict[str, Any]) -> dict[str, Any]:
    p = Picker(author)

    url_entities = ((p.get("entities") or {}).get("url") or {}).get("urls") or []
    links = [entry.get("expanded_url") for entry in url_entities if entry.get("expanded_url")]
    links += [url for url in urls_in(author.get("description")) if url not in links]

    return account_record(
        PLATFORM,
        account_id=p.get("id"),
        url=p.get("url"),
        handle=p.get("userName"),
        display_name=p.get("name"),
        bio=p.get("description"),
        links=links,
        followers=to_count(p.get("followers")),
        following=to_count(p.get("following")),
        posts_count=to_count(p.get("statusesCount")),
        created_at=to_utc(p.get("createdAt")),
        verified=to_bool(p.get("isVerified")),
        location=p.get("location") or None,
        is_private=to_bool(p.get("protected")),
        extra=p.extra(),
        raw=author,
    )


def _post_type(item: dict[str, Any]) -> str:
    if item.get("isRetweet"):
        return "retweet"
    if item.get("isQuote"):
        return "quote"
    if item.get("isReply"):
        return "reply"
    return "original"


def _video_duration(item: dict[str, Any]) -> float | None:
    for media in (item.get("extendedEntities") or {}).get("media") or []:
        millis = (media.get("video_info") or {}).get("duration_millis")
        if millis is not None:
            return millis / 1000

    return None


def requested_items(payload: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items that answer what was asked for.

    Sources of replies ask for `conversationIds`. The Actor then also returns tweets that are
    not replies to those conversations: promoted tweets (ads from other accounts, with no mark
    that tells them apart; found in LOS40 on 2026-10-21). Without this they became posts and
    accounts of the project. Only replies to the requested conversations are kept; sources that
    do not ask for conversations (posts, searches) are not filtered.
    """
    actor_input = payload.get("input") or (payload.get("options") or {}).get("input") or {}
    asked = {str(conversation) for conversation in actor_input.get("conversationIds") or []}
    if not asked:
        return items
    return [
        item
        for item in items
        if item.get("isReply") and str(item.get("conversationId")) in asked
    ]


def normalize_tweet(item: dict[str, Any]) -> list[dict[str, Any]]:
    """A tweet of the account (post + its author's profile) or a reply (comment)."""
    if item.get("noResults") or not item.get("id"):
        return []

    p = Picker(item)
    entities = p.get("entities") or {}
    author = p.get("author") or {}
    text = p.first("fullText", "text")
    p.use("text", "fullText")

    tweet_id = str(p.get("id"))
    conversation_id = p.get("conversationId")
    in_reply_to = p.get("inReplyToId")

    hashtags = [tag.get("text") for tag in entities.get("hashtags") or []]
    mentions = clean_mentions(
        [user.get("screen_name") for user in entities.get("user_mentions") or []]
    )
    urls = [url.get("expanded_url") for url in entities.get("urls") or []]

    metrics_likes = to_count(p.get("likeCount"))
    metrics_replies = to_count(p.get("replyCount"))
    created_at = to_utc(p.get("createdAt"))

    # A reply inside a conversation collected for replies -> comment of the root tweet.
    if p.get("isReply") and conversation_id and str(conversation_id) != tweet_id:
        parent = (
            str(in_reply_to) if in_reply_to and str(in_reply_to) != str(conversation_id) else None
        )
        p.use("isRetweet", "isQuote")

        comment = comment_record(
            PLATFORM,
            comment_id=tweet_id,
            post_id=str(conversation_id),
            parent_comment_id=parent,
            url=p.get("url"),
            author_id=author.get("id"),
            author_handle=author.get("userName"),
            author_name=author.get("name"),
            author_verified=to_bool(author.get("isVerified")),
            created_at=created_at,
            text_raw=text,
            likes=metrics_likes,
            replies_count=metrics_replies,
            mentions=mentions,
            reply_to_handle=p.get("inReplyToUsername"),  # who it answers (also at depth 0)
            raw=item,
        )
        comment["extra"] = p.extra()
        return [comment]

    place = p.get("place") or None

    post = post_record(
        PLATFORM,
        post_id=tweet_id,
        url=p.get("url"),
        author_id=author.get("id"),
        author_handle=author.get("userName"),
        created_at=created_at,
        text_raw=text,
        lang=p.get("lang"),
        post_type=_post_type(item),
        is_pinned=to_bool(p.get("isPinned")),
        hashtags=hashtags,
        mentions=mentions,
        urls=urls,
        location=place,
        duration_s=_video_duration(item),
        metrics={
            "likes": metrics_likes,
            "comments": metrics_replies,
            "shares": to_count(p.get("retweetCount")),
            "quotes": to_count(p.get("quoteCount")),
            "views": to_count(p.get("viewCount")),
            "saves": to_count(p.get("bookmarkCount")),
        },
        raw=item,
    )
    p.use("isReply", "isRetweet", "isQuote")
    post["extra"] = p.extra()

    records = [post]
    if author.get("id"):
        records.append(normalize_author(author))

    return records
