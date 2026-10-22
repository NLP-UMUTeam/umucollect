import json

import pytest

from umucollect.config.schema import NormalizationConfig, UMUCollectProjectConfig
from umucollect.normalize.common import comment_record, post_record
from umucollect.normalize.fields import CORE_FIELDS, apply_field_policy


def a_post():
    return post_record(
        "instagram",
        post_id="p1",
        url="https://www.instagram.com/p/AB/",
        author_handle="bbk",
        created_at="2026-10-01T00:00:00+00:00",
        text_raw="hola",
        hashtags=["bbl26"],
        music={"title": "song"},
        metrics={"likes": 0, "views": 500, "saves": 3},
        extra={"isPinned": True, "paidPartnership": False},
        raw={"id": "p1", "everything": "else"},
    ) | {"collection": {"run_id": "R1", "source_id": "s"}}


def policy(**values):
    return NormalizationConfig(**values)


def test_profiles():
    full = apply_field_policy(a_post(), policy(profile="full"))
    standard = apply_field_policy(a_post(), policy())  # default
    minimal = apply_field_policy(a_post(), policy(profile="minimal"))

    assert "raw" in full and "extra" in full
    assert "raw" not in standard and standard["extra"] == {
        "isPinned": True,
        "paidPartnership": False,
    }
    assert standard["hashtags"] == ["bbl26"]
    assert set(minimal) == CORE_FIELDS["post"] | {
        "author_id",
        "author_handle",
        "created_at",
        "title",
        "text_raw",
        "post_type",
        "metrics",
        "media_refs",
    }
    assert minimal["metrics"] == {"likes": 0, "views": 500, "saves": 3}  # 0 is kept


def test_keep_raw_and_keep_extra_override_the_profile():
    assert "raw" in apply_field_policy(a_post(), policy(keep_raw=True))
    assert "extra" not in apply_field_policy(a_post(), policy(keep_extra=False))
    assert "extra" in apply_field_policy(a_post(), policy(profile="minimal", keep_extra=True))
    assert "raw" not in apply_field_policy(a_post(), policy(profile="full", keep_raw=False))


def test_include_is_a_whitelist_with_dotted_paths():
    record = apply_field_policy(
        a_post(),
        policy(fields={"post": {"include": ["text_raw", "metrics.likes", "extra.isPinned"]}}),
    )

    assert set(record) == CORE_FIELDS["post"] | {"text_raw", "metrics", "extra"}
    assert record["metrics"] == {"likes": 0}
    assert record["extra"] == {"isPinned": True}


def test_exclude_is_a_blacklist_with_dotted_paths():
    original = a_post()
    record = apply_field_policy(
        original, policy(fields={"post": {"exclude": ["music", "hashtags", "metrics.saves"]}})
    )

    assert "music" not in record and "hashtags" not in record
    assert record["metrics"] == {"likes": 0, "views": 500}
    assert original["metrics"]["saves"] == 3  # the input record is not modified


def test_rules_are_per_record_type():
    config = policy(fields={"comment": {"include": ["likes"]}})
    comment = comment_record(
        "instagram",
        comment_id="c1",
        post_url="https://www.instagram.com/p/AB/",
        likes=2,
        text_raw="x",
    ) | {"collection": {}}

    assert "text_raw" in apply_field_policy(a_post(), config)  # posts unaffected
    trimmed = apply_field_policy(comment, config)
    assert set(trimmed) == CORE_FIELDS["comment"] | {"likes"}
    assert trimmed["post_url"] == "https://www.instagram.com/p/AB/"  # core link kept


def test_yaml_validation():
    with pytest.raises(ValueError, match="unknown field"):
        policy(fields={"post": {"include": ["likez"]}})
    with pytest.raises(ValueError, match="not a dict field"):
        policy(fields={"post": {"exclude": ["text_raw.something"]}})
    with pytest.raises(ValueError, match="always kept"):
        policy(fields={"comment": {"exclude": ["post_id"]}})
    with pytest.raises(ValueError):
        policy(profile="huge")


def test_minimal_profile_end_to_end_still_links_and_feeds_stats(tmp_path):
    """normalize + index with the smallest profile: comments still linked, stats and export work."""
    from umucollect.export import run_export
    from umucollect.pipeline.index import index_all
    from umucollect.pipeline.normalize import normalize_all
    from umucollect.stats import compute_stats

    config = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "paths": {"base": str(tmp_path)},
            "normalization": {"profile": "minimal"},
            "sources": [
                {"id": "posts", "platform": "instagram", "backend": "apify"},
                {"id": "comments", "platform": "instagram", "backend": "apify"},
            ],
        }
    )
    raw = {
        "posts": {
            "runs": [
                {
                    "actor_id": "apify/instagram-scraper",
                    "items": [
                        {
                            "id": "p1",
                            "url": "https://www.instagram.com/p/AB/",
                            "type": "Image",
                            "ownerUsername": "bbk",
                            "caption": "hola",
                            "likesCount": 0,
                            "commentsCount": 1,
                        }
                    ],
                }
            ]
        },
        "comments": {
            "runs": [
                {
                    "actor_id": "apify/instagram-comment-scraper",
                    "items": [
                        {
                            "id": "c1",
                            "postUrl": "https://www.instagram.com/p/AB/",
                            "text": "genial",
                            "likesCount": 4,
                        }
                    ],
                }
            ]
        },
    }
    for source_id, payload in raw.items():
        path = tmp_path / "raw" / source_id / "20261008T100000Z.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"collected_at": "2026-10-08T10:00:00+00:00", **payload}))

    normalize_all(config)
    index_all(config)

    posts_file = tmp_path / "normalized/instagram/20261008T100000Z/posts.jsonl"
    [post] = [json.loads(line) for line in posts_file.open()]
    assert "raw" not in post and "extra" not in post

    [row] = compute_stats(config)["rows"]
    assert (row["posts"], row["comments"], row["comments_declared"]) == (1, 1, 1)

    from umucollect.config.schema import ExportConfig

    result = run_export(
        config,
        ExportConfig(id="c", format="jsonl", dataset="comments", fields=["post_id", "likes"]),
        run_id="R",
    )
    assert [json.loads(line) for line in result.path.open()] == [{"post_id": "p1", "likes": 4}]


def test_add_puts_fields_on_top_of_the_profile():
    record = apply_field_policy(
        a_post(),
        policy(
            profile="minimal",
            fields={"post": {"add": ["hashtags", "extra.isPinned"], "exclude": ["metrics.saves"]}},
        ),
    )

    minimal = apply_field_policy(a_post(), policy(profile="minimal"))
    assert set(record) == set(minimal) | {"hashtags", "extra"}
    assert record["hashtags"] == ["bbl26"]
    assert record["extra"] == {"isPinned": True}
    assert record["metrics"] == {"likes": 0, "views": 500}  # saves removed


def test_include_and_add_together_are_rejected():
    with pytest.raises(ValueError, match="either include"):
        policy(fields={"post": {"include": ["text_raw"], "add": ["hashtags"]}})
    with pytest.raises(ValueError, match="unknown field"):
        policy(fields={"post": {"add": ["hashtagz"]}})
