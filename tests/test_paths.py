"""Parts of a project: paths.rrss (social networks) and paths.news, with the old layout as default."""

from pathlib import Path

from umucollect.config.paths import format_path, manifests_dir, rrss_dir
from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.export import _output_path
from umucollect.pipeline.media import media_root_path
from umucollect.pipeline.normalize import normalized_root
from umucollect.pipeline.run import manifest_path
from umucollect.pipeline.runs import raw_source_dir
from umucollect.project import prepare_project


def make_config(base, **paths):
    return UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "test"},
            "paths": {"base": str(base), **paths},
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
            "exports": [{"id": "posts_csv", "format": "csv", "dataset": "posts"}],
        }
    )


def all_paths(config):
    return {
        "database": format_path(config.storage.database.path, config),
        "raw": raw_source_dir(config, config.sources[0]),
        "normalized": normalized_root(config),
        "media": media_root_path(config),
        "manifest": manifest_path(config, "R1"),
        "export": _output_path(config, config.exports[0], "R1"),
    }


def test_without_rrss_the_paths_are_those_of_before(tmp_path):
    config = make_config(tmp_path)

    assert rrss_dir(config) == tmp_path
    assert all_paths(config) == {
        "database": tmp_path / "db.sqlite",
        "raw": tmp_path / "raw" / "ig_posts",
        "normalized": tmp_path / "normalized",
        "media": tmp_path / "media",
        "manifest": tmp_path / "manifests" / "R1.json",
        "export": tmp_path / "exports" / "posts_csv_R1.csv",
    }


def test_rrss_holds_everything_of_the_social_networks(tmp_path):
    config = make_config(tmp_path, rrss="{base}/rrss")
    rrss = tmp_path / "rrss"

    assert rrss_dir(config) == rrss
    assert manifests_dir(config) == rrss / "manifests"
    assert all_paths(config) == {
        "database": rrss / "db.sqlite",
        "raw": rrss / "raw" / "ig_posts",
        "normalized": rrss / "normalized",
        "media": rrss / "media",
        "manifest": rrss / "manifests" / "R1.json",
        "export": rrss / "exports" / "posts_csv_R1.csv",
    }


def test_explicit_storage_paths_with_base_keep_their_meaning(tmp_path):
    config = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "test"},
            "paths": {"base": str(tmp_path), "rrss": "{base}/rrss"},
            "storage": {"media": {"path": "{base}/media"}},
        }
    )

    assert media_root_path(config) == tmp_path / "media"
    assert format_path(config.storage.database.path, config) == tmp_path / "rrss" / "db.sqlite"


def test_news_part_and_placeholders(tmp_path):
    config = make_config(tmp_path)

    assert format_path("{news}/db.sqlite", config) == tmp_path / "news" / "db.sqlite"
    assert format_path("{rrss}/x_{id}", config, id="a") == Path(f"{tmp_path}/x_a")


def test_prepare_creates_logs_in_base_and_the_rest_in_rrss(tmp_path):
    paths = prepare_project(make_config(tmp_path, rrss="{base}/rrss"))

    assert paths["logs"] == tmp_path / "logs"
    assert paths["manifests"] == tmp_path / "rrss" / "manifests"
    assert (tmp_path / "rrss" / "raw").is_dir()
    assert (tmp_path / "logs").is_dir()
