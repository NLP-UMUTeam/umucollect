"""
Who interacts with whom: the `interactions` and `users` datasets of `umucollect export`, computed
from the posts and comments of the project database (nothing new is collected). They are the
edges and the nodes of a graph of users (context/GRAFO_INTERACCIONES.md); drawing and analysing
the graph is left to other tools (Gephi, networkx...).

`interactions`, one row per edge, from `source_user` to `target_user`:
- `comment`: the author of a comment -> the author of the post it is on.
- `reply`: the author of a reply -> who it answers (`reply_to_handle`, comment threads).
- `mention`: the author of a post or comment -> each account in its `mentions`, except who the
  comment answers (`reply_to_handle`: the "@" it starts with, already a `reply` or `comment`).
- `collaboration`: the author of a post -> each co-author (`collaborators`: Instagram
  collaborations, Facebook collaborators).

`users`, one row per user and platform, with their counts and whether they are an account of the
project (`is_project_account`: its profile is in the `accounts` table, which only has the profiles
asked for; a co-author of one of its posts is not). Users are compared without "@" and in lowercase ("Los40" = "los40"); on Facebook, where
there is no username, the display name is used.
"""

from __future__ import annotations

from typing import Any

INTERACTION_FIELDS = [
    "platform",
    "source_user",
    "target_user",
    "type",
    "record_id",
    "post_id",
    "created_at",
    "account",
    "category",
]
USER_FIELDS = [
    "platform",
    "user",
    "posts",
    "comments",
    "comments_received",
    "replies_given",
    "replies_received",
    "mentions_given",
    "mentions_received",
    "collaborations",
    "first_seen",
    "last_seen",
    "is_project_account",
]


def user_key(name: Any) -> str | None:
    """A user as compared everywhere: no "@", no surrounding spaces, lowercase."""
    if not name:
        return None
    key = str(name).strip().lstrip("@").strip().lower()
    return key or None


def _author(record: dict[str, Any]) -> str | None:
    return user_key(record.get("author_handle") or record.get("author_name"))


def interactions(
    posts: list[dict[str, Any]],
    comments: list[dict[str, Any]],
    all_posts: list[dict[str, Any]] | None = None,
) -> list[dict]:
    """Edges between users, in the order of the posts and comments given. `all_posts` (default:
    `posts`) is where the author of a commented post is looked up, so that a date filter on the
    posts does not lose the edges of comments on older posts."""
    post_author = {
        (post["platform"], str(post.get("post_id"))): _author(post)
        for post in (posts if all_posts is None else all_posts)
    }
    rows: list[dict[str, Any]] = []

    def edge(record: dict[str, Any], source: str, target: str | None, kind: str) -> None:
        if not target or target == source:  # no self-loops (an account on its own post)
            return
        collection = record.get("collection") or {}
        rows.append(
            {
                "platform": record["platform"],
                "source_user": source,
                "target_user": target,
                "type": kind,
                "record_id": record.get("id"),
                "post_id": record.get("post_id"),
                "created_at": record.get("created_at"),
                "account": collection.get("account"),
                "category": collection.get("category"),
            }
        )

    for post in posts:
        source = _author(post)
        if source:
            for mention in post.get("mentions") or []:
                edge(post, source, user_key(mention), "mention")
            for collaborator in post.get("collaborators") or []:
                edge(post, source, user_key(collaborator), "collaboration")

    for comment in comments:
        source = _author(comment)
        if not source:
            continue
        edge(
            comment,
            source,
            post_author.get((comment["platform"], str(comment.get("post_id")))),
            "comment",
        )
        # Who it answers: on replies, a `reply` edge. On X, top-level comments also have it (the
        # post's author, written as "@Los40" at the start): already the `comment` edge.
        replied = user_key(comment.get("reply_to_handle"))
        if comment.get("parent_comment_id"):
            edge(comment, source, replied, "reply")
        for mention in comment.get("mentions") or []:
            if user_key(mention) != replied:
                edge(comment, source, user_key(mention), "mention")

    return rows


def users(
    posts: list[dict[str, Any]],
    comments: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    project_accounts: set[tuple[str, str]] | None = None,
) -> list[dict]:
    """One row per user and platform: what they wrote and the interactions they gave and got.
    `project_accounts`: (platform, user) of the profiles in the `accounts` table; without it, the
    authors of posts collected from an account of the project."""
    table: dict[tuple[str, str], dict[str, Any]] = {}

    def row(platform: str, user: str) -> dict[str, Any]:
        key = (platform, user)
        if key not in table:
            table[key] = {field: 0 for field in USER_FIELDS}
            table[key].update(
                platform=platform,
                user=user,
                first_seen=None,
                last_seen=None,
                is_project_account=False,
            )
        return table[key]

    def seen(entry: dict[str, Any], when: str | None) -> None:
        if when:
            entry["first_seen"] = min(filter(None, [entry["first_seen"], when]))
            entry["last_seen"] = max(filter(None, [entry["last_seen"], when]))

    for post in posts:
        author = _author(post)
        if author:
            entry = row(post["platform"], author)
            entry["posts"] += 1
            seen(entry, post.get("created_at"))
            if project_accounts is None and (post.get("collection") or {}).get("account"):
                entry["is_project_account"] = True

    for comment in comments:
        author = _author(comment)
        if author:
            entry = row(comment["platform"], author)
            entry["comments"] += 1
            seen(entry, comment.get("created_at"))

    counters = {
        "comment": (None, "comments_received"),
        "reply": ("replies_given", "replies_received"),
        "mention": ("mentions_given", "mentions_received"),
        "collaboration": (None, "collaborations"),
    }
    for edge in edges:
        given, received = counters[edge["type"]]
        if given:
            row(edge["platform"], edge["source_user"])[given] += 1
        target = row(edge["platform"], edge["target_user"])
        target[received] += 1
        seen(target, edge.get("created_at"))

    for platform, user in project_accounts or ():
        if (platform, user) in table:
            table[(platform, user)]["is_project_account"] = True

    return sorted(table.values(), key=lambda entry: (entry["platform"], entry["user"]))
