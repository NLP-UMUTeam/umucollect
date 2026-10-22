"""
Position of every comment in its thread (post -> top-level comment -> replies), so that each text
can be read with what it answers. Computed per platform and collection run, with the posts and
comments of that run (pipeline/normalize.py):

- `depth`: 0 for top-level comments, parent depth + 1 for replies (1 if the parent is missing).
- `root_comment_id`: the top-level comment of the thread (its own id at depth 0).
- `parent_missing`: the parent is not in the run (then `depth` 1 is an assumption).
- `reply_to_handle`: who a reply answers. X gives it (`inReplyToUsername`); on platforms that
  flatten threads under the top-level comment (Instagram, TikTok, YouTube) the "@handle" at the
  start of the text, else the author of the parent; None at depth 0.
- `is_creator`: the comment's author is the post's author (the account answering its audience);
  None if the post is not in the run.
- `context_id`: id of the text it answers: the parent comment, or the post at depth 0. Whether a
  text needs that context to be understood ("yo tmb 😍😍") is an annotation, left to UMUAnnotator.
"""

from __future__ import annotations

import re
from typing import Any

from umucollect.normalize.common import record_id

# Platforms whose replies all hang from the top-level comment (one level): a missing parent is
# then the root of the thread.
FLAT_THREADS = {"instagram", "tiktok", "youtube"}

LEADING_MENTION = re.compile(r"^\s*@([A-Za-z0-9_.]+)")


def _same_author(comment: dict[str, Any], post: dict[str, Any]) -> bool:
    if comment.get("author_id") and comment.get("author_id") == post.get("author_id"):
        return True
    handle = (comment.get("author_handle") or "").lstrip("@").lower()
    return bool(handle) and handle == (post.get("author_handle") or "").lstrip("@").lower()


def set_thread(comments: list[dict[str, Any]], posts: list[dict[str, Any]]) -> None:
    """Fill the thread fields of the comments of one platform and run (in place)."""
    by_id = {comment["comment_id"]: comment for comment in comments}
    post_by_id = {post["post_id"]: post for post in posts if post.get("post_id")}
    post_by_url = {(post.get("url") or "").rstrip("/"): post for post in posts if post.get("url")}

    def climb(comment: dict[str, Any], seen: set) -> tuple[int, str | None]:
        """(depth, root id) of a comment."""
        parent_id = comment.get("parent_comment_id")
        if not parent_id:
            return 0, comment["comment_id"]
        parent = by_id.get(parent_id)
        if parent is None or parent_id in seen:
            flat = comment["platform"] in FLAT_THREADS
            return 1, parent_id if flat else None
        depth, root = climb(parent, seen | {parent_id})
        return depth + 1, root

    for comment in comments:
        depth, root = climb(comment, {comment["comment_id"]})
        parent_id = comment.get("parent_comment_id")
        parent = by_id.get(parent_id) if parent_id else None
        platform = comment["platform"]

        if comment.get("depth") is None:
            comment["depth"] = depth
        comment["root_comment_id"] = root
        comment["parent_missing"] = bool(parent_id) and parent is None

        if parent_id and not comment.get("reply_to_handle"):
            mention = LEADING_MENTION.match(comment.get("text_raw") or "")
            if mention:
                comment["reply_to_handle"] = mention.group(1)
            elif parent is not None:
                comment["reply_to_handle"] = parent.get("author_handle") or parent.get(
                    "author_name"
                )

        post = post_by_id.get(comment.get("post_id")) or post_by_url.get(
            (comment.get("post_url") or "").rstrip("/")
        )
        comment["is_creator"] = _same_author(comment, post) if post is not None else None

        if parent_id:
            comment["context_id"] = record_id(platform, "comment", parent_id)
        elif post is not None:
            comment["context_id"] = post["id"]
        elif comment.get("post_id"):
            comment["context_id"] = record_id(platform, "post", comment["post_id"])
