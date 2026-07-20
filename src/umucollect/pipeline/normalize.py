from __future__ import annotations

from pathlib import Path

from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig
from umucollect.io.json import read_json, write_jsonl
from umucollect.normalize.youtube import normalize_youtube_search_raw
from umucollect.normalize.instagram import normalize_instagram_raw
from umucollect.normalize.twitter import normalize_twitter_raw
from umucollect.pipeline.sources import select_sources

def _format_path(template: str, base: str) -> Path:
    return Path(template.format(base=base))


def _raw_source_dir(config: UMUCollectProjectConfig, source: SourceConfig) -> Path:
    base = config.paths.base
    raw_root = _format_path(config.storage.raw.path, base=base)
    return raw_root / source.id


def _normalized_source_dir(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
) -> Path:
    base = config.paths.base
    normalized_root = _format_path(config.storage.normalized.path, base=base)
    return normalized_root / source.id


def normalize_source(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
) -> Path:
    """Normalize one collected source into JSONL."""
    if source.platform == "youtube" and source.backend == "api":
        raw_path = _raw_source_dir(config, source) / "search_raw.json"
        output_path = _normalized_source_dir(config, source) / "items.jsonl"

        raw_payload = read_json(raw_path)
        rows = normalize_youtube_search_raw(raw_payload)

        return write_jsonl(output_path, rows)

    if source.platform == "instagram" and source.backend == "apify":
        raw_path = _raw_source_dir(config, source) / "instagram_raw.json"
        output_path = _normalized_source_dir(config, source) / "items.jsonl"

        raw_payload = read_json(raw_path)
        rows = normalize_instagram_raw(raw_payload)

        return write_jsonl(output_path, rows)

    if source.platform == "twitter" and source.backend == "apify":
        raw_path = _raw_source_dir(config, source) / "twitter_raw.json"
        output_path = _normalized_source_dir(config, source) / "items.jsonl"

        raw_payload = read_json(raw_path)
        rows = normalize_twitter_raw(raw_payload)

        return write_jsonl(output_path, rows)

    raise ValueError(
        f"Unsupported source platform/backend: "
        f"{source.platform!r}/{source.backend!r}"
    )


def normalize_all(
    config: UMUCollectProjectConfig,
    *,
    source_id: str | None = None,
) -> list[Path]:
    paths = []

    for source in select_sources(config, source_id):
        path = normalize_source(config, source)
        paths.append(path)

    return paths