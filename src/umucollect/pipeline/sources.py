from __future__ import annotations

from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig


def get_source_by_id(
    config: UMUCollectProjectConfig,
    source_id: str,
) -> SourceConfig:
    """Return one source by id or raise a clear error."""
    for source in config.sources:
        if source.id == source_id:
            return source

    available = ", ".join(source.id for source in config.sources)
    raise ValueError(
        f"Unknown source {source_id!r}. "
        f"Available sources: {available}"
    )


def select_sources(
    config: UMUCollectProjectConfig,
    source_id: str | None = None,
) -> list[SourceConfig]:
    """Return all sources or one selected source."""
    if source_id is None:
        return config.sources

    return [get_source_by_id(config, source_id)]