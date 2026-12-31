"""The example of context/GRAFO_INTERACCIONES.md: ana comments a LOS40 post, bea replies to her,
carla comments and mentions aitana."""

import json

from umucollect.config.schema import ExportConfig, UMUCollectProjectConfig
from umucollect.export import run_export
from umucollect.interactions import interactions, users
from umucollect.normalize.common import comment_record, post_record
from umucollect.store import SQLiteStore


def example():
    collection = {"account": "los40", "category": "evento", "run_id": "R1"}
    post = post_record(
        "instagram",
        post_id="P1",
        author_handle="los40spain",
        text_raw="¡Gala!",
        created_at="2026-10-20T09:00:00+00:00",
        mentions=["LOS40Spain"],  # itself: no edge
    ) | {"collection": collection}
    ana = comment_record(
        "instagram",
        comment_id="1",
        post_id="P1",
        author_handle="ana",
        text_raw="¡Qué ganas de la gala!",
        created_at="2026-10-21T10:00:00+00:00",
    ) | {"collection": collection}
    bea = comment_record(
        "instagram",
        comment_id="2",
        post_id="P1",
        parent_comment_id="1",
        author_handle="bea",
        reply_to_handle="ana",
        mentions=["ana"],
        text_raw="@ana yo también 😍",
        created_at="2026-10-21T10:05:00+00:00",
    ) | {"collection": collection}
    carla = comment_record(
        "instagram",
        comment_id="3",
        post_id="P1",
        author_handle="Carla",
        mentions=["aitana"],
        text_raw="Necesitamos a @aitana",
        created_at="2026-10-21T10:07:00+00:00",
    ) | {"collection": collection}
    return [post], [ana, bea, carla]


def test_edges_of_the_example():
    posts, comments = example()
    edges = interactions(posts, comments)

    assert [(e["source_user"], e["type"], e["target_user"]) for e in edges] == [
        ("ana", "comment", "los40spain"),
        ("bea", "comment", "los40spain"),
        ("bea", "reply", "ana"),  # the "@ana" it starts with is the reply, not another mention
        ("carla", "comment", "los40spain"),  # users compared in lowercase
        ("carla", "mention", "aitana"),
    ]
    assert edges[2] == {
        "platform": "instagram",
        "source_user": "bea",
        "target_user": "ana",
        "type": "reply",
        "record_id": "instagram:comment:2",
        "post_id": "P1",
        "created_at": "2026-10-21T10:05:00+00:00",
        "account": "los40",
        "category": "evento",
    }


def test_users_of_the_example():
    posts, comments = example()
    rows = {row["user"]: row for row in users(posts, comments, interactions(posts, comments))}

    assert sorted(rows) == ["aitana", "ana", "bea", "carla", "los40spain"]  # one node each
    assert rows["los40spain"]["comments_received"] == 3
    assert rows["los40spain"]["posts"] == 1
    assert rows["los40spain"]["is_project_account"] is True
    assert rows["ana"]["replies_received"] == 1 and rows["ana"]["comments"] == 1
    assert rows["bea"]["replies_given"] == 1
    assert rows["aitana"]["mentions_received"] == 1
    assert rows["aitana"]["comments"] == 0 and rows["aitana"]["is_project_account"] is False
    assert rows["aitana"]["first_seen"] == "2026-10-21T10:07:00+00:00"


def test_export_datasets(tmp_path):
    config = UMUCollectProjectConfig.model_validate(
        {"project": {"id": "t"}, "paths": {"base": str(tmp_path)}}
    )
    store = SQLiteStore(tmp_path / "db.sqlite")
    store.init()
    posts, comments = example()
    for record in [*posts, *comments]:
        store.upsert(record)

    edges = run_export(
        config, ExportConfig(id="i", format="jsonl", dataset="interactions"), run_id="R"
    )
    assert len([json.loads(line) for line in edges.path.open()]) == 5

    nodes = run_export(config, ExportConfig(id="u", format="csv", dataset="users"), run_id="R")
    header, *lines = nodes.path.read_text(encoding="utf-8").splitlines()
    assert header.startswith("platform,user,posts,comments")
    assert len(lines) == 5


def test_x_top_level_comment_does_not_mention_the_post_author_again():
    posts, _ = example()
    x_post = posts[0] | {"platform": "twitter", "id": "twitter:post:P1", "mentions": []}
    reply = comment_record(
        "twitter",
        comment_id="9",
        post_id="P1",
        author_handle="fan",
        reply_to_handle="los40spain",  # X gives it also at depth 0
        mentions=["los40spain", "aitana"],
        text_raw="@los40spain que venga @aitana",
    )
    edges = interactions([x_post], [reply])
    assert [(e["type"], e["target_user"]) for e in edges] == [
        ("comment", "los40spain"),
        ("mention", "aitana"),
    ]


def test_collaborations_and_project_accounts():
    """A post of another account with LOS40 as co-author (carac_los40, 2026-10-23)."""
    collection = {"account": "los40", "run_id": "R1"}
    own = post_record(
        "instagram", post_id="P1", author_handle="los40spain", collaborators=["los40usa"]
    ) | {"collection": collection}
    theirs = post_record(
        "instagram", post_id="P2", author_handle="carac_los40", collaborators=["los40spain"]
    ) | {"collection": collection}

    edges = interactions([own, theirs], [])
    assert [(e["source_user"], e["type"], e["target_user"]) for e in edges] == [
        ("los40spain", "collaboration", "los40usa"),
        ("carac_los40", "collaboration", "los40spain"),
    ]
    rows = {
        r["user"]: r
        for r in users([own, theirs], [], edges, project_accounts={("instagram", "los40spain")})
    }
    assert rows["los40spain"]["is_project_account"] is True
    assert rows["carac_los40"]["is_project_account"] is False  # only a co-author
    assert rows["los40usa"]["collaborations"] == 1
    assert rows["los40spain"]["collaborations"] == 1
