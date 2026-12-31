import io
import json
from datetime import UTC, datetime

from typer.testing import CliRunner

from umucollect.cli.main import app
from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.io.json import write_json
from umucollect.stats import compute_stats, parse_since
from umucollect.stats_view import write_stats_csv
from umucollect.store import SQLiteStore

R1, R2 = "20261006T080000Z", "20261007T080000Z"
T1, T2 = "2026-10-06T08:00:00+00:00", "2026-10-07T08:00:00+00:00"


def make_project(tmp_path):
    config = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "demo"},
            "paths": {"base": str(tmp_path)},
            "sources": [
                {"id": "ig_posts", "platform": "instagram", "backend": "apify"},
                {
                    "id": "ig_comments",
                    "platform": "instagram",
                    "backend": "apify",
                    "options": {"inputs_from": {"source": "ig_posts", "field": "url"}},
                },
                {"id": "yt", "platform": "youtube", "backend": "api", "connector": "channel"},
            ],
        }
    )

    # Raw files: one Instagram run with known cost, one older without (collected before costs
    # were recorded), and a YouTube run (official API: no cost).
    write_json(
        tmp_path / f"raw/ig_posts/{R2}.json",
        {"collected_at": T2, "runs": [{"apify_run": {"usageTotalUsd": 0.01}}]},
    )
    write_json(tmp_path / f"raw/ig_posts/{R1}.json", {"collected_at": T1, "runs": [{}]})
    write_json(
        tmp_path / f"raw/ig_comments/{R2}.json",
        {"collected_at": T2, "apify_run": {"usageTotalUsd": 0.002}},
    )
    write_json(tmp_path / f"raw/yt/{R2}.json", {"collected_at": T2, "connector": "youtube/channel"})

    store = SQLiteStore(tmp_path / "db.sqlite")
    store.init()

    def upsert(record_type, platform, native, run, when, source, **fields):
        store.upsert(
            {
                "id": f"{platform}:{record_type}:{native}",
                "record_type": record_type,
                "platform": platform,
                f"{record_type}_id": native,
                "collection": {"run_id": run, "collected_at": when, "source_id": source},
                **fields,
            }
        )

    for run, when, followers in ((R1, T1, 100), (R2, T2, 130)):
        upsert(
            "account", "instagram", "a1", run, when, "ig_posts", handle="acc", followers=followers
        )
        upsert(
            "post",
            "instagram",
            "p1",
            run,
            when,
            "ig_posts",
            author_handle="acc",
            text_raw="first post",
            metrics={"likes": 10 + followers // 10, "comments": 4},
        )
    upsert(
        "post",
        "instagram",
        "p2",
        R2,
        T2,
        "ig_posts",
        author_handle="acc",
        text_raw="new post",
        metrics={"likes": 0, "comments": 0},
    )
    for n in range(3):
        upsert(
            "comment",
            "instagram",
            f"c{n}",
            R2,
            T2,
            "ig_comments",
            post_id="p1",
            author_handle=f"fan{n}",
            likes=n,
            text_raw=f"comment {n}",
        )
    upsert("account", "youtube", "UC1", R2, T2, "yt", handle="@chan", followers=5)
    upsert("post", "youtube", "v1", R2, T2, "yt", metrics={"likes": 1, "comments": 0, "views": 9})

    for n, status in enumerate(("ok", "ok", "failed")):
        store.record_media(
            {
                "media_id": f"instagram:post:p1:image:{n}",
                "platform": "instagram",
                "owner_type": "post",
                "owner_id": "p1",
                "role": "image",
                "position": n,
                "run_id": R2,
                "downloaded_at": T2,
                "status": status,
                "size_bytes": 1024 * 1024 if status == "ok" else None,
            }
        )

    write_json(
        tmp_path / f"manifests/{R2}.json",
        {
            "run_id": R2,
            "status": "problems",
            "seconds": 12.5,
            "cost_usd": 0.012,
            "problems": ["collect x: failed"],
        },
    )
    return config


def test_parse_since():
    now = datetime(2026, 10, 8, 10, 0, tzinfo=UTC)
    assert parse_since(None, now=now) == datetime(2026, 10, 7, 10, 0, tzinfo=UTC)
    assert parse_since("today", now=now) == datetime(2026, 10, 8, tzinfo=UTC)
    assert parse_since("7d", now=now) == datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
    assert parse_since("2026-10-07", now=now) == datetime(2026, 10, 7, tzinfo=UTC)


def test_summary_by_platform(tmp_path):
    result = compute_stats(make_project(tmp_path), since="2026-10-07")
    rows = {row["platform"]: row for row in result["rows"]}

    instagram = rows["instagram"]
    assert (instagram["accounts"], instagram["posts"], instagram["comments"]) == (1, 2, 3)
    assert instagram["posts_new"] == 1  # p2 first seen in the second run
    assert instagram["comments_pct"] == 75.0  # 3 collected of 4 declared
    assert (instagram["files_ok"], instagram["files_failed"], instagram["files_mb"]) == (2, 1, 2.0)
    assert instagram["files_pct"] == 66.7
    assert instagram["runs"] == 2
    # 0.01 + 0.002 known; the first run of ig_posts has no recorded cost
    assert instagram["cost_usd"] == 0.012 and instagram["cost_unknown_runs"] == 1

    youtube = rows["youtube"]
    assert youtube["comments"] == 0  # a real zero, not unknown
    assert youtube["cost_usd"] == 0.0 and youtube["cost_unknown_runs"] == 0

    totals = result["totals"]
    assert (totals["posts"], totals["comments"], totals["runs"]) == (3, 3, 2)
    assert totals["comments_pct"] == 75.0


def test_accounts_history_and_top(tmp_path):
    result = compute_stats(make_project(tmp_path), top=2, with_history=True)

    accounts = {row["handle"]: row for row in result["accounts"]}
    assert accounts["acc"]["followers"] == 130
    assert accounts["acc"]["followers_change"] == 30
    assert accounts["@chan"]["followers_change"] is None  # only one snapshot

    assert [post["id"] for post in result["top_posts"]] == ["instagram:post:p1", "youtube:post:v1"]
    assert result["top_comments"][0]["author_handle"] == "fan2"

    followers = [point["followers"] for point in result["history"]["instagram:account:a1"]]
    assert followers == [100, 130]
    likes = [point["likes"] for point in result["history"]["instagram:post:p1"]]
    assert likes == [20, 23]

    assert result["last_run"]["status"] == "problems"
    assert result["last_run"]["cost_usd"] == 0.012


def test_by_source_and_account_and_platform_filter(tmp_path):
    config = make_project(tmp_path)

    by_source = {row["source"]: row for row in compute_stats(config, by="source")["rows"]}
    assert by_source["ig_comments"]["comments"] == 3
    assert by_source["ig_comments"]["cost_usd"] == 0.002

    by_account = {row["account"]: row for row in compute_stats(config, by="account")["rows"]}
    assert by_account["instagram:acc"]["comments"] == 3

    only_youtube = compute_stats(config, platforms=["youtube"])
    assert [row["platform"] for row in only_youtube["rows"]] == ["youtube"]


def test_field_fill_rates(tmp_path):
    fields = compute_stats(make_project(tmp_path), with_fields=True)["fields"]
    rates = {(f["table"], f["platform"], f["field"]): f["pct"] for f in fields}

    assert rates[("posts", "instagram", "text_raw")] == 100.0
    assert rates[("posts", "instagram", "metrics.likes")] == 100.0
    # 0 likes is a real value (0 is not null), so it counts as filled.
    assert rates[("comments", "instagram", "likes")] == 100.0
    assert rates[("comments", "instagram", "text_raw")] == 100.0


def test_csv_and_cli(tmp_path):
    config_path = tmp_path / "project.yaml"
    config_path.write_text(
        f"project: {{id: demo}}\npaths: {{base: {tmp_path}}}\n"
        "sources:\n  - {id: ig_posts, platform: instagram, backend: apify}\n"
    )
    make_project(tmp_path)

    stream = io.StringIO()
    write_stats_csv(compute_stats(make_project(tmp_path)), stream)
    header, *lines = stream.getvalue().strip().splitlines()
    assert header.startswith("platform,")
    assert lines[-1].startswith("TOTAL,")

    result = CliRunner().invoke(app, ["stats", str(config_path), "--format", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["project_id"] == "demo"

    table = CliRunner().invoke(app, ["stats", str(config_path), "--top", "1"])
    assert table.exit_code == 0, table.output
    assert "TOTAL" in table.output and "Top posts" in table.output


def test_project_without_database(tmp_path):
    config = UMUCollectProjectConfig.model_validate(
        {"project": {"id": "empty"}, "paths": {"base": str(tmp_path)}}
    )
    assert "No database yet" in compute_stats(config)["error"]


def test_cost_of_a_source_without_records_is_counted(tmp_path):
    """An Actor that found nothing still costs its start; by source it has its own row."""
    config = make_project(tmp_path)
    config.sources.append(
        config.sources[1].model_copy(
            update={"id": "fb_comments", "platform": "apify", "backend": "actor"}
        )
    )
    write_json(
        tmp_path / f"raw/fb_comments/{R2}.json",
        {"collected_at": T2, "apify_run": {"usageTotalUsd": 0.001}},
    )

    by_source = {row["source"]: row for row in compute_stats(config, by="source")["rows"]}
    assert by_source["fb_comments"]["cost_usd"] == 0.001
    assert by_source["fb_comments"]["posts"] == 0
    assert "yt_never_run" not in by_source


def test_cost_of_sources_no_longer_in_the_yaml_still_counts(tmp_path):
    """A platform turned off (disabled_platforms) keeps its runs and cost in the totals."""
    config = make_project(tmp_path)
    write_json(
        tmp_path / f"raw/ig_old_posts/{R2}.json",
        {
            "collected_at": T2,
            "platform": "instagram",
            "backend": "apify",
            "runs": [{"apify_run": {"usageTotalUsd": 1.5}}],
        },
    )

    costs = compute_stats(config, by="source")["cost_by_source"]
    assert costs["ig_old_posts"]["cost_usd"] == 1.5
    assert costs["ig_old_posts"]["runs"] == 1
