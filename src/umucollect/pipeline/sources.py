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

def social_part(config: UMUCollectProjectConfig) -> UMUCollectProjectConfig:
    """The project without the sites of its news: with a `news:` block, the `sites:` of the YAML
    are phase 1 of its news, crawled by the `news` step into `paths.web` (pipeline/news.py),
    not by `collect` into `paths.rrss`. Without `news:`, the project as it is."""
    if config.news is None or not any(source.kind == "web" for source in config.sources):
        return config
    return config.model_copy(
        update={"sources": [source for source in config.sources if source.kind != "web"]}
    )
