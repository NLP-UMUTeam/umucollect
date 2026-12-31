import json

import pytest

from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.pipeline import collect as collect_module
from umucollect.pipeline.collect import ChainError, collect_all_raw, resolve_chained_source
from umucollect.pipeline.index import index_all
from umucollect.pipeline.normalize import _deduplicate, normalize_all


def make_config(base, sources):
    return UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "test"},
            "paths": {"base": str(base)},
            "credentials": [{"id": "apify_main", "provider": "apify", "env": "APIFY_TOKEN"}],
            "sources": sources,
        }
    )


POSTS = {
    "id": "posts",
    "platform": "apify",
    "backend": "actor",
    "credential": "apify_main",
    "options": {"actor_id": "apify/facebook-posts-scraper", "input": {"resultsLimit": 3}},
}
COMMENTS = {
    "id": "comments",
    "platform": "apify",
    "backend": "actor",
    "credential": "apify_main",
    "options": {
        "actor_id": "apify/facebook-comments-scraper",
        "input": {"resultsLimit": 50},
        "inputs_from": {
            "source": "posts",
            "field": "url",
            "input_key": "startUrls",
            "as_object": "url",
        },
    },
}


def test_chained_source_gets_inputs_from_previous_source(tmp_path):
    config = make_config(tmp_path, [POSTS, COMMENTS])
    collected = {
        "posts": {
            "items": [
                {"postId": "1", "url": "https://fb/1"},
                {"postId": "2", "url": "https://fb/2"},
                {"postId": "2", "url": "https://fb/2"},  # duplicates are removed
                {"error": "x", "url": "https://fb/err"},  # error items are ignored
            ]
        }
    }

    source = resolve_chained_source(config.sources[1], collected)

    assert source.options["input"] == {
        "resultsLimit": 50,
        "startUrls": [{"url": "https://fb/1"}, {"url": "https://fb/2"}],
    }
    assert "inputs_from" not in source.options
    assert config.sources[1].options["input"] == {"resultsLimit": 50}  # YAML config untouched

    with pytest.raises(ChainError):
        resolve_chained_source(config.sources[1], {})


def test_collect_runs_chain_in_one_run_and_isolates_failures(tmp_path, monkeypatch):
    failing = {**POSTS, "id": "broken"}
    config = make_config(tmp_path, [failing, POSTS, COMMENTS])
    calls = []

    def fake_actor(source, resolver):
        calls.append((source.id, source.options["input"]))
        if source.id == "broken":
            raise RuntimeError("Apify down")
        items = [{"postId": "1", "url": "https://fb/1"}] if source.id == "posts" else []
        return {
            "actor_id": source.options["actor_id"],
            "input": source.options["input"],
            "items": items,
            "linked_datasets": {},
        }

    monkeypatch.setattr(collect_module, "run_apify_actor_source", fake_actor)

    results = collect_all_raw(config)

    assert [r.source_id for r in results] == ["broken", "posts", "comments"]
    assert "Apify down" in results[0].error
    assert results[1].path and results[2].path
    assert calls[-1] == ("comments", {"resultsLimit": 50, "startUrls": [{"url": "https://fb/1"}]})

    run_ids = {json.loads(r.path.read_text())["run_id"] for r in results[1:]}
    assert len(run_ids) == 1  # same run for the whole collection


def test_chained_source_without_inputs_is_skipped(tmp_path, monkeypatch):
    config = make_config(tmp_path, [POSTS, COMMENTS])
    monkeypatch.setattr(
        collect_module,
        "run_apify_actor_source",
        lambda source, resolver: {"actor_id": "a", "input": {}, "items": [], "linked_datasets": {}},
    )

    results = collect_all_raw(config)

    assert results[1].skipped and "no items" in results[1].skipped


def test_duplicates_are_merged_not_replaced():
    from_post = {"id": "instagram:comment:c1", "post_id": "1", "url": None, "likes": 6}
    from_comments_actor = {
        "id": "instagram:comment:c1",
        "post_id": None,
        "url": "https://c1",
        "likes": 6,
    }

    [merged] = _deduplicate([from_post, from_comments_actor])

    assert merged["post_id"] == "1" and merged["url"] == "https://c1"


def test_normalized_output_by_platform_and_only_non_empty_files(tmp_path):
    config = make_config(
        tmp_path, [{**POSTS, "options": {"actor_id": "apify/facebook-posts-scraper"}}]
    )
    raw = tmp_path / "raw/posts/20261006T100000Z.json"
    raw.parent.mkdir(parents=True)
    raw.write_text(
        json.dumps(
            {
                "source_id": "posts",
                "run_id": "20261006T100000Z",
                "collected_at": "2026-10-06T10:00:00+00:00",
                "actor_id": "apify/facebook-posts-scraper",
                "items": [{"postId": "1", "url": "https://fb/1", "likes": 0}],
            }
        )
    )

    results = normalize_all(config)

    run_dir = tmp_path / "normalized/facebook/20261006T100000Z"
    assert results == {"facebook/20261006T100000Z": {"account": 0, "post": 1, "comment": 0}}
    assert sorted(p.name for p in run_dir.iterdir()) == ["posts.jsonl"]

    indexed = index_all(config)
    assert indexed == {"facebook/20261006T100000Z": {"inserted": 1}}


def test_run_pipeline_runs_steps_in_order_and_stops_at_failure(tmp_path, monkeypatch):
    from umucollect.pipeline import run as run_module

    config = make_config(tmp_path, [])
    calls = []

    def ok(name):
        return lambda config, run_id: calls.append(name) or run_module.StepResult([f"{name} ok"])

    def broken(config, run_id):
        calls.append("media")
        raise ValueError("disk full")

    monkeypatch.setattr(
        run_module,
        "STEPS",
        {
            "collect": ok("collect"),
            "media": broken,
            "normalize": ok("normalize"),
            "index": ok("index"),
        },
    )

    with pytest.raises(run_module.StepFailed) as failure:
        run_module.run_pipeline(config, echo=lambda line: None, run_id="R1")

    assert failure.value.step == "media"
    assert calls == ["collect", "media"]  # nothing indexed after the failure
    assert config.pipeline.steps == ["collect", "media", "normalize", "index"]  # default

    # The manifest is written even when the run stops.
    manifest = json.loads((tmp_path / "manifests/R1.json").read_text())
    assert manifest["status"] == "stopped"
    assert [(s["step"], s["status"]) for s in manifest["steps"]] == [
        ("collect", "ok"),
        ("media", "failed"),
    ]
    assert "disk full" in manifest["steps"][1]["error"]


def test_run_pipeline_goes_on_when_a_source_fails_in_collect(tmp_path, monkeypatch):
    """E.g. an account that does not exist on one platform: the others are still processed."""
    from umucollect.pipeline import run as run_module
    from umucollect.pipeline.collect import CollectResult

    config = make_config(tmp_path, [])
    calls = []

    monkeypatch.setattr(
        run_module,
        "collect_all_raw",
        lambda config, run_id: [
            CollectResult(
                "yt_missing",
                error="ValueError: YouTube channel not found",
            ),
            CollectResult(
                "fb_posts",
                error="ApifyApiError: run finished with status FAILED",
                failed_run={"id": "r9", "status": "FAILED", "usageTotalUsd": 0.002},
            ),
            CollectResult("ig_comments", skipped="nothing to collect"),
        ],
    )

    def ok(name):
        return lambda config, run_id: calls.append(name) or run_module.StepResult([f"{name} ok"])

    monkeypatch.setattr(
        run_module,
        "STEPS",
        {
            "collect": run_module._collect,
            "media": ok("media"),
            "normalize": ok("normalize"),
            "index": ok("index"),
        },
    )

    problems = run_module.run_pipeline(config, echo=lambda line: None, run_id="R2")

    assert calls == ["media", "normalize", "index"]  # the run was not stopped
    assert problems == [
        "collect yt_missing: ValueError: YouTube channel not found",
        "collect fb_posts: ApifyApiError: run finished with status FAILED",
    ]

    manifest = json.loads((tmp_path / "manifests/R2.json").read_text())
    assert manifest["status"] == "problems"
    assert manifest["cost_usd"] == 0.002  # a failed Apify run also costs money
    sources = {s["source_id"]: s["status"] for s in manifest["steps"][0]["details"]["sources"]}
    assert sources == {"yt_missing": "error", "fb_posts": "error", "ig_comments": "skipped"}


def test_payload_items_understands_youtube_payloads():
    from umucollect.pipeline.collect import payload_items

    channel = {"video_pages": [{"items": [{"id": "v1"}, {"id": "v2"}]}]}
    search = {"responses": [{"query": "q", "response": {"items": [{"id": {"videoId": "v3"}}]}}]}

    assert [video["id"] for video in payload_items(channel)] == ["v1", "v2"]
    assert len(payload_items(search)) == 1


def test_run_only_normalizes_and_indexes_what_it_collected(tmp_path, monkeypatch):
    """A platform not collected in this run (turned off, failed, nothing new) is not processed
    again; when it is collected again, it goes in as usual. Valid for any platform."""
    from umucollect.pipeline import run as run_module

    config = UMUCollectProjectConfig.model_validate(
        {"project": {"id": "t"}, "paths": {"base": str(tmp_path)}}
    )
    normalized, indexed = [], []
    monkeypatch.setattr(
        run_module, "normalize_all", lambda c, run_id=None: normalized.append(run_id) or {}
    )
    monkeypatch.setattr(
        run_module, "index_all", lambda c, run_id=None: indexed.append(run_id) or {}
    )
    monkeypatch.setattr(run_module, "collect_all_raw", lambda c, run_id=None: [])
    monkeypatch.setattr(run_module, "download_all_media", lambda c: {})

    run_module.run_pipeline(config, echo=lambda line: None, run_id="R2")
    assert normalized == ["R2"] and indexed == ["R2"]

    # Without a collect step (e.g. only normalize and index by hand): the latest runs, as before.
    config.pipeline.steps = ["normalize", "index"]
    run_module.run_pipeline(config, echo=lambda line: None, run_id="R3")
    assert normalized[-1] is None and indexed[-1] is None
