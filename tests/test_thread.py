from umucollect.normalize.common import comment_record, post_record
from umucollect.normalize.thread import set_thread


def tiktok_thread():
    post = post_record(
        "tiktok",
        post_id="v1",
        url="https://www.tiktok.com/@los40spain/video/v1",
        author_id="acc",
        author_handle="los40spain",
        text_raw="Nueva gira",
    )
    top = comment_record(
        "tiktok",
        comment_id="c1",
        post_id="v1",
        author_id="u1",
        author_handle="ana",
        text_raw="Este miércoles 21 en Pamplona, que ganas👍🥰",
    )
    reply = comment_record(
        "tiktok",
        comment_id="c2",
        post_id="v1",
        parent_comment_id="c1",
        author_id="u2",
        author_handle="bea",
        text_raw="Yo tmb 😍😍😍",
    )
    to_someone = comment_record(
        "tiktok",
        comment_id="c3",
        post_id="v1",
        parent_comment_id="c1",
        author_id="acc",
        author_handle="los40spain",
        text_raw="@bea nos vemos allí",
    )
    orphan = comment_record(
        "tiktok",
        comment_id="c4",
        post_id="v1",
        parent_comment_id="c0",
        author_id="u3",
        author_handle="carla",
        text_raw="Yo vendo 2 por si alguien le interesan",
    )
    return post, [top, reply, to_someone, orphan]


def test_thread_fields():
    post, comments = tiktok_thread()
    top, reply, to_someone, orphan = comments
    set_thread(comments, [post])

    assert [c["depth"] for c in comments] == [0, 1, 1, 1]
    assert [c["root_comment_id"] for c in comments] == ["c1", "c1", "c1", "c0"]  # flat: root
    assert [c["parent_missing"] for c in comments] == [False, False, False, True]
    assert top["reply_to_handle"] is None  # answers the post
    assert reply["reply_to_handle"] == "ana"  # the author of its parent
    assert to_someone["reply_to_handle"] == "bea"  # "@bea" at the start wins
    assert orphan["reply_to_handle"] is None  # parent not collected, no @
    assert [c["is_creator"] for c in comments] == [False, False, True, False]
    assert top["context_id"] == "tiktok:post:v1"
    assert reply["context_id"] == "tiktok:comment:c1"


def test_is_creator_unknown_without_the_post_and_tree_platforms():
    _, comments = tiktok_thread()
    set_thread(comments, [])
    assert {c["is_creator"] for c in comments} == {None}
    assert comments[0]["context_id"] == "tiktok:post:v1"  # from post_id

    # Trees (X, Facebook): a missing parent leaves the root unknown.
    deep = [
        comment_record("x", comment_id="a", post_id="p", parent_comment_id="gone", text_raw="hola"),
    ]
    set_thread(deep, [])
    assert deep[0]["root_comment_id"] is None
    assert deep[0]["parent_missing"] is True


def test_x_keeps_its_reply_to_handle_and_facebook_depth():
    comments = [
        comment_record("x", comment_id="r", post_id="p", reply_to_handle="los40", text_raw="ok"),
        comment_record("facebook", comment_id="f", post_id="p", depth=2, text_raw="hola"),
    ]
    set_thread(comments, [])
    assert comments[0]["reply_to_handle"] == "los40"
    assert comments[1]["depth"] == 2  # given by the platform (threadingDepth)
