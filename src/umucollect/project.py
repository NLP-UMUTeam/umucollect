from __future__ import annotations

from pathlib import Path

from umucollect.config.paths import resolve_project_paths
from umucollect.config.schema import UMUCollectProjectConfig


def prepare_project(config: UMUCollectProjectConfig) -> dict[str, Path]:
    paths = resolve_project_paths(config)

    directory_keys = ["base", "rrss", "raw", "normalized", "media"]

    for key in directory_keys:
        paths[key].mkdir(parents=True, exist_ok=True)

    database_path = paths.get("database")
    if database_path:
        database_path.parent.mkdir(parents=True, exist_ok=True)

    for key, path in paths.items():
        if key.startswith("export:"):
            if path.suffix:
                path.parent.mkdir(parents=True, exist_ok=True)
            else:
                path.mkdir(parents=True, exist_ok=True)

    logs_dir = paths["base"] / "logs"
    manifests_dir = paths["rrss"] / "manifests"
    exports_dir = paths["rrss"] / "exports"

    logs_dir.mkdir(parents=True, exist_ok=True)
    manifests_dir.mkdir(parents=True, exist_ok=True)
    exports_dir.mkdir(parents=True, exist_ok=True)

    paths["logs"] = logs_dir
    paths["manifests"] = manifests_dir
    paths["exports"] = exports_dir

    return paths