from __future__ import annotations

from pathlib import Path
from typing import Any

from umucollect.config.schema import UMUCollectProjectConfig


def build_context(config: UMUCollectProjectConfig) -> dict[str, str]:
    base = config.paths.base

    return {
        "base": base,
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