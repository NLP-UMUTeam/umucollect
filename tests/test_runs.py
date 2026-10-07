import json
import sqlite3
from datetime import UTC, datetime

import pytest

from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.pipeline import collect as collect_module
from umucollect.pipeline.collect import collect_source_raw
from umucollect.pipeline.index import index_all
from umucollect.pipeline.normalize import normalize_all
from umucollect.pipeline.runs import (
    LEGACY_RUN_ID,
    list_raw_runs,
    new_run_id,
    resolve_run_id,
)


def make_config(base):
    return UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "test"},
            "paths": {"base": str(base)},
            "credentials": [{"id": "apify_main", "provider": "apify", "env": "APIFY_TOKEN"}],
            "sources": [
                {
                    "id": "ig_posts",
                    "platform": "instagram",
                    "backend": "apify",
                    "link": "https://www.instagram.com/bilbaobbklive/",
                    "credential": "apify_main",
                }
            ],
        }
    )


def fake_instagram_result(likes):
    return {
        "actor_id": "apify/instagram-scraper",
        "runs": [
            {
                "actor_id": "apify/instagram-scraper",
                "resultsType": "posts",
                "items": [{"id": "1", "url": "u", "likesCount": likes}],
            }
        ],
    }


@pytest.fixture
def config(tmp_path, monkeypatch):
    results = iter([fake_instagram_result(10), fake_instagram_result(12)])
    monkeypatch.setattr(
        collect_module,
        "run_instagram_apify_source",
        lambda source, resolver: next(results),
    )
    return make_config(tmp_path)


def test_new_run_id_format():
    now = datetime(2026, 10, 5, 11, 8, 27, tzinfo=UTC)
    assert new_run_id(now) == "20261005T110827Z"


def test_collect_twice_keeps_both_raw_files(config):
    source = config.sources[0]

    first = collect_source_raw(config, source, run_id="20261005T100000Z")
    second = collect_source_raw(config, source, run_id="20261005T110000Z")

    assert first != second
    assert first.exists() and second.exists()
    assert list_raw_runs(config, source) == ["20261005T100000Z", "20261005T110000Z"]
    assert json.loads(first.read_text())["run_id"] == "20261005T100000Z"


def test_same_run_id_twice_does_not_overwrite(config):
    source = config.sources[0]

    first = collect_source_raw(config, source, run_id="20261005T100000Z")
    second = collect_source_raw(config, source, run_id="20261005T100000Z")

    assert first.name == "20261005T100000Z.json"
    assert second.name == "20261005T100000Z_2.json"
    assert json.loads(first.read_text())["runs"][0]["items"][0]["likesCount"] == 10


def test_legacy_raw_file_is_the_oldest_run(config):
    source = config.sources[0]
    legacy_dir = config.paths.base + "/raw/ig_posts"
    collect_source_raw(config, source, run_id="20261005T100000Z")
    (collect_module.Path(legacy_dir) / "instagram_raw.json").write_text("{}")

    assert list_raw_runs(config, source) == [LEGACY_RUN_ID, "20261005T100000Z"]


def test_resolve_run_id():
    assert resolve_run_id(["a", "b"], None, source_id="s") == "b"
    assert resolve_run_id(["a", "b"], "a", source_id="s") == "a"

    with pytest.raises(ValueError):
        resolve_run_id(["a"], "x", source_id="s")

    with pytest.raises(ValueError):
        resolve_run_id([], None, source_id="s")


def _post_row(config):
    with sqlite3.connect(config.paths.base + "/db.sqlite") as connection:
        likes, seen_count = connection.execute(
            "SELECT likes, seen_count FROM posts WHERE id = 'instagram:post:1'"
        ).fetchone()
        snapshots = connection.execute(
            "SELECT COUNT(*) FROM snapshots WHERE record_id = 'instagram:post:1'"
        ).fetchone()[0]
    return likes, seen_count, snapshots


def test_normalize_and_index_keep_history(config):
    source = config.sources[0]
    collect_source_raw(config, source, run_id="20261005T100000Z")
    collect_source_raw(config, source, run_id="20261005T110000Z")

    normalize_all(config, run_id="20261005T100000Z")
    normalize_all(config)  # latest run
    index_all(config, run_id="20261005T100000Z")
    index_all(config)
    index_all(config)  # same run again: must not be counted twice

    assert _post_row(config) == (12, 2, 2)  # latest likes, seen in 2 runs, 2 snapshots


def test_indexing_older_run_after_newer_keeps_newer_data(config):
    source = config.sources[0]
    collect_source_raw(config, source, run_id="20261005T100000Z")
    collect_source_raw(config, source, run_id="20261005T110000Z")
    normalize_all(config, run_id="20261005T100000Z")
    normalize_all(config, run_id="20261005T110000Z")

    index_all(config, run_id="20261005T110000Z")
    index_all(config, run_id="20261005T100000Z")

    assert _post_row(config) == (12, 2, 2)


def test_linked_datasets_are_fetched_once_and_errors_kept():
    from umucollect.connectors.apify.actor import fetch_linked_datasets
    from umucollect.connectors.apify.client import ApifyApiError

    class FakeClient:
        def __init__(self):
            self.calls = []

        def get_dataset_items_by_url(self, url):
            self.calls.append(url)
            if url == "bad":
                raise ApifyApiError("404")
            return [{"cid": "c1"}]

    client = FakeClient()
    items = [
        {"id": "1", "commentsDatasetUrl": "ds"},
        {"id": "2", "commentsDatasetUrl": "ds"},
        {"id": "3", "commentsDatasetUrl": "bad", "authorMeta": {"followDatasetUrl": "f"}},
    ]

    linked = fetch_linked_datasets(client, items)

    assert client.calls == ["ds", "bad"]
    assert linked["commentsDatasetUrl"]["ds"] == {"items": [{"cid": "c1"}]}
    assert linked["commentsDatasetUrl"]["bad"]["items"] == []
    assert "404" in linked["commentsDatasetUrl"]["bad"]["error"]
