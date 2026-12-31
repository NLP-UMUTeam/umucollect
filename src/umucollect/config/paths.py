"""Paths of a project.

`paths.base` is the project folder; `paths.rrss` (default `{base}`) the part of what is collected
from social networks, `paths.news` (default `{base}/news`) the part of its news and `paths.web`
(default `{base}/web`) phase 1 of its news (the URLs of its sites, can be shared). Path templates
of the YAML (`storage.*.path`, `exports[].path`) can use `{base}`, `{rrss}`, `{news}`, `{web}`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from umucollect.config.schema import UMUCollectProjectConfig


def part_dirs(config: UMUCollectProjectConfig) -> dict[str, str]:
    """`base`, `rrss`, `news` and `web` of the project, with `{base}` filled in."""
    base = config.paths.base
    return {
        "base": base,
        "rrss": config.paths.rrss.format(base=base),
        "news": config.paths.news.format(base=base),
        "web": config.paths.web.format(base=base),
    }


def format_path(template: str, config: UMUCollectProjectConfig, **extra: Any) -> Path:
    """A path template of the YAML with `{base}`, `{rrss}`, `{news}`, `{web}` (and `extra`)."""
    return Path(template.format(**part_dirs(config), **extra))


def rrss_dir(config: UMUCollectProjectConfig) -> Path:
    """Folder of the social networks part: its manifests/, stats/ and exports/ go here."""
    return Path(part_dirs(config)["rrss"])


def manifests_dir(config: UMUCollectProjectConfig) -> Path:
    return rrss_dir(config) / "manifests"


def build_context(config: UMUCollectProjectConfig) -> dict[str, str]:
    return {
        **part_dirs(config),
        "project_id": config.project.id,
        "project_name": config.project.name or config.project.id,
        "timezone": config.project.timezone,
    }


def render_template(value: str | None, context: dict[str, Any]) -> str | None:
    if value is None:
        return None

    return value.format(**context)


def resolve_project_paths(config: UMUCollectProjectConfig) -> dict[str, Path]:
    context = build_context(config)

    paths: dict[str, Path] = {
        "base": Path(render_template(config.paths.base, context) or "."),
        "rrss": Path(context["rrss"] or "."),
        "database": Path(render_template(config.storage.database.path, context) or ""),
        "raw": Path(render_template(config.storage.raw.path, context) or ""),
        "normalized": Path(render_template(config.storage.normalized.path, context) or ""),
        "media": Path(render_template(config.storage.media.path, context) or ""),
    }

    for export in config.exports:
        if export.path:
            paths[f"export:{export.id}"] = Path(render_template(export.path, context) or "")

        target = export.target or {}
        if target.get("path"):
            paths[f"export:{export.id}:target"] = Path(
                render_template(target["path"], context) or ""
            )

    return paths
