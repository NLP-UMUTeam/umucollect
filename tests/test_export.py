import csv
import json

import pytest

from umucollect.config.schema import ExportConfig, UMUCollectProjectConfig
from umucollect.export import ExportError, default_fields, resolve, run_export, run_exports
from umucollect.store import SQLiteStore


def record(record_type, native_id, platform="instagram", **fields):
    base = {
        "id": f"{platform}:{record_type}:{native_id}",
        "record_type": record_type,
        "platform": platform,
        f"{record_type}_id": native_id,
        "collection": {
            "run_id": "R1",
            "source_id": "s",
            "collected_at": fields.pop("collected_at", "2026-10-06T10:00:00+00:00"),
        },
    }
    base.update(fields)
    return base


@pytest.fixture
def project(tmp_path):
    config = UMUCollectProjectConfig.model_validate(
        {"project": {"id": "t"}, "paths": {"base": str(tmp_path)}}
    )
    store = SQLiteStore(tmp_path / "db.sqlite")
    store.init()
    store.upsert(record("account", "a1", handle="bbk", followers=100))
    store.upsert(
        record(
            "post",
            "p1",
            author_handle="bbk",
            created_at="2026-10-01T00:00:00+00:00",
            text_raw="hola",
            hashtags=["bbl26", "music"],
            media_refs=["instagram:post:p1:image:1"],
            metrics={"likes": 0, "views": 500},
        )
    )
    store.upsert(
        record(
            "post",
            "p2",
            platform="tiktok",
            author_handle="BBK",
            created_at="2026-09-01T00:00:00+00:00",
            metrics={"likes": 7},
            collected_at="2026-09-02T00:00:00+00:00",
        )
    )
    store.upsert(record("comment", "c1", post_id="p1", author_handle="fan", likes=3))
    store.record_media(
        {
            "media_id": "instagram:post:p1:image:1",
            "platform": "instagram",
            "owner_type": "post",
            "owner_id": "p1",
            "role": "image",
            "position": 1,
            "file_path": "instagram/post/p1/01_image.jpg",
            "run_id": "R1",
            "downloaded_at": "2026-10-06T10:00:00+00:00",
            "status": "ok",
        }
    )
    return config


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def read_jsonl(path):
    return [json.loads(line) for line in open(path, encoding="utf-8")]


def test_resolve_dotted_paths():
    item = {"metrics": {"likes": 0}, "media_refs": ["m0", "m1"], "text": None}
    assert resolve(item, "metrics.likes") == 0
    assert resolve(item, "media_refs.1") == "m1"
    assert resolve(item, "media_refs.5") is None
    assert resolve(item, "metrics.missing.deeper") is None


def test_csv_with_fields_keeps_zero_and_writes_lists_as_json(project, tmp_path):
    export = ExportConfig(
        id="posts_csv",
        format="csv",
        dataset="posts",
        fields=["platform", "metrics.likes", "metrics.views", "hashtags", "media_refs.0"],
        path="{base}/out/{id}_{run_id}.csv",
    )

    result = run_export(project, export, run_id="R9")

    assert result.path == tmp_path / "out" / "posts_csv_R9.csv"
    assert result.rows == 2
    rows = read_csv(result.path)
    assert rows[0] == {
        "platform": "instagram",
        "metrics.likes": "0",  # a real 0, not empty
        "metrics.views": "500",
        "hashtags": '["bbl26", "music"]',
        "media_refs.0": "instagram:post:p1:image:1",
    }
    assert rows[1]["metrics.views"] == ""  # missing -> empty cell


def test_csv_without_fields_uses_main_columns(project):
    result = run_export(project, ExportConfig(id="x", format="csv", dataset="posts"), run_id="R")

    assert list(read_csv(result.path)[0]) == default_fields("posts")
    assert "metrics.likes" in default_fields("posts")
    assert "seen_count" in default_fields("posts")


def test_jsonl_whole_records_and_selected_fields(project):
    whole = run_export(
        project, ExportConfig(id="a", format="jsonl", dataset="accounts"), run_id="R"
    )
    [account] = read_jsonl(whole.path)
    assert account["handle"] == "bbk" and account["seen_count"] == 1

    picked = run_export(
        project,
        ExportConfig(id="c", format="jsonl", dataset="comments", fields=["author_handle", "likes"]),
        run_id="R",
    )
    assert read_jsonl(picked.path) == [{"author_handle": "fan", "likes": 3}]


def test_filters(project):
    def rows(**filters):
        export = ExportConfig(
            id="f", format="jsonl", dataset="posts", fields=["post_id"], filters=filters
        )
        return [row["post_id"] for row in read_jsonl(run_export(project, export, run_id="R").path)]

    assert rows(platforms=["tiktok"]) == ["p2"]
    assert rows(accounts=["@bbk"]) == ["p1", "p2"]  # case-insensitive, @ ignored
    assert rows(since="2026-10-01") == ["p1"]  # collected since
    assert rows(published_since="2026-09-15") == ["p1"]  # published since


def test_media_and_snapshots_datasets(project):
    media = run_export(project, ExportConfig(id="m", format="csv", dataset="media"), run_id="R")
    [row] = read_csv(media.path)
    assert row["file_path"] == "instagram/post/p1/01_image.jpg"

    snapshots = run_export(
        project,
        ExportConfig(
            id="s", format="jsonl", dataset="snapshots", filters={"platforms": ["tiktok"]}
        ),
        run_id="R",
    )
    [snapshot] = read_jsonl(snapshots.path)
    assert snapshot["record_id"] == "tiktok:post:p2"
    assert snapshot["metrics"] == {"likes": 7}


def test_invalid_combinations(project):
    with pytest.raises(ValueError):
        ExportConfig(id="x", format="csv", dataset="nonsense")

    assert ExportConfig(id="x", format="csv", dataset="normalized_items").dataset == "posts"

    with pytest.raises(ExportError):
        run_export(
            project,
            ExportConfig(id="x", format="csv", dataset="media", filters={"accounts": ["bbk"]}),
            run_id="R",
        )

    with pytest.raises(ExportError):
        run_export(project, ExportConfig(id="x", format="sqlite", dataset="posts"), run_id="R")


def test_run_exports_from_the_yaml(project, tmp_path):
    project.exports = [
        ExportConfig(id="one", format="csv", dataset="posts"),
        ExportConfig(id="two", format="jsonl", dataset="comments"),
    ]

    assert [r.export_id for r in run_exports(project, run_id="R")] == ["one", "two"]
    assert [r.export_id for r in run_exports(project, run_id="R", export_id="two")] == ["two"]
    assert (tmp_path / "exports" / "one_R.csv").exists()

    with pytest.raises(ExportError):
        run_exports(project, run_id="R", export_id="missing")


def test_no_database_gives_a_clear_error(tmp_path):
    config = UMUCollectProjectConfig.model_validate(
        {"project": {"id": "t"}, "paths": {"base": str(tmp_path / "empty")}}
    )
    with pytest.raises(ExportError, match="No database"):
        run_export(config, ExportConfig(id="x", format="csv", dataset="posts"), run_id="R")


def test_export_as_a_pipeline_step(project, tmp_path):
    from umucollect.pipeline.run import run_pipeline

    project.exports = [ExportConfig(id="daily_posts", format="csv", dataset="posts")]
    project.pipeline.steps = ["export"]

    problems = run_pipeline(project, echo=lambda line: None, run_id="R7")

    assert problems == []
    assert (tmp_path / "exports" / "daily_posts_R7.csv").exists()
    manifest = json.loads((tmp_path / "manifests" / "R7.json").read_text())
    assert manifest["steps"][0]["details"]["daily_posts"]["rows"] == 2


def test_comments_with_their_context(project, tmp_path):
    """parent.*, post.* and context.* give what each comment answers, without another query."""
    store = SQLiteStore(tmp_path / "db.sqlite")
    store.upsert(
        record(
            "comment",
            "c2",
            post_id="p1",
            parent_comment_id="c1",
            text_raw="Yo tmb 😍😍😍",
            context_id="instagram:comment:c1",
        )
    )
    store.upsert(record("comment", "c1", post_id="p1", author_handle="fan", text_raw="que ganas"))

    result = run_export(
        project,
        ExportConfig(
            id="ctx",
            format="jsonl",
            dataset="comments",
            fields=[
                "comment_id",
                "context_id",
                "context.text_raw",
                "parent.author_handle",
                "post.text_raw",
            ],
        ),
        run_id="R",
    )
    rows = {row["comment_id"]: row for row in read_jsonl(result.path)}
    assert rows["c2"] == {
        "comment_id": "c2",
        "context_id": "instagram:comment:c1",
        "context.text_raw": "que ganas",  # its parent
        "parent.author_handle": "fan",
        "post.text_raw": "hola",
    }
    assert rows["c1"]["context.text_raw"] == "hola"  # top-level: the post
    assert rows["c1"]["parent.author_handle"] is None

    with pytest.raises(ExportError, match="only apply to comments"):
        run_export(
            project,
            ExportConfig(id="x", format="jsonl", dataset="posts", fields=["context.text_raw"]),
            run_id="R",
        )
