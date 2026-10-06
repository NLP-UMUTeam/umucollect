"""
Run identifiers and per-run raw file paths.

Every `collect` invocation gets a run id (UTC timestamp, e.g. 20261005T110827Z). Raw files are
written per source and run, so a new collection never overwrites a previous one:

    {raw}/<source_id>/<run_id>.json

Raw files written by older versions (raw/<source_id>/<platform>_raw.json) are still readable as
the "legacy" run, the oldest one.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig

RUN_ID_FORMAT = "%Y%m%dT%H%M%SZ"
RUN_ID_PATTERN = re.compile(r"^\d{8}T\d{6}Z(_\d+)?$")

LEGACY_RUN_ID = "legacy"
LEGACY_RAW_FILENAMES = (
    "search_raw.json",
    "instagram_raw.json",
    "twitter_raw.json",
    "actor_raw.json",
)


def new_run_id(now: datetime | None = None) -> str:
    """Return a run id for the current UTC time."""
    now = now or datetime.now(UTC)
    return now.astimezone(UTC).strftime(RUN_ID_FORMAT)


def _format_path(template: str, base: str) -> Path:
    return Path(template.format(base=base))


def raw_source_dir(config: UMUCollectProjectConfig, source: SourceConfig) -> Path:
    return _format_path(config.storage.raw.path, base=config.paths.base) / source.id


def _legacy_raw_path(directory: Path) -> Path | None:
    for filename in LEGACY_RAW_FILENAMES:
        path = directory / filename
        if path.exists():
            return path

    return None


def _list_runs(directory: Path, suffix: str, legacy_exists: bool) -> list[str]:
    """Return run ids found in a directory, oldest first (legacy before any timestamped run)."""
    runs: list[str] = []

    if directory.exists():
        runs = sorted(
            path.name[: -len(suffix)]
            for path in directory.iterdir()
            if path.name.endswith(suffix) and RUN_ID_PATTERN.match(path.name[: -len(suffix)])
        )

    if legacy_exists:
        runs.insert(0, LEGACY_RUN_ID)

    return runs


def list_raw_runs(config: UMUCollectProjectConfig, source: SourceConfig) -> list[str]:
    directory = raw_source_dir(config, source)
    return _list_runs(directory, ".json", _legacy_raw_path(directory) is not None)


def resolve_run_id(available: list[str], run_id: str | None, *, source_id: str) -> str:
    """Return the requested run id, or the latest one when run_id is None."""
    if not available:
        raise ValueError(f"No runs found for source {source_id!r}")

    if run_id is None:
        return available[-1]

    if run_id not in available:
        raise ValueError(
            f"Run {run_id!r} not found for source {source_id!r}. "
            f"Available runs: {', '.join(available)}"
        )

    return run_id


def raw_run_path(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
    run_id: str,
) -> Path:
    directory = raw_source_dir(config, source)

    if run_id == LEGACY_RUN_ID:
        legacy_path = _legacy_raw_path(directory)
        if legacy_path is None:
            raise ValueError(f"No legacy raw file for source {source.id!r}")
        return legacy_path

    return directory / f"{run_id}.json"


def new_raw_run_path(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
    run_id: str,
) -> tuple[str, Path]:
    """Return a raw path for run_id that does not exist yet.

    If two collections of the same source start within the same second, the second one gets
    a suffix (20261005T110827Z_2) instead of overwriting the first.
    """
    candidate = run_id
    counter = 2

    while (path := raw_run_path(config, source, candidate)).exists():
        candidate = f"{run_id}_{counter}"
        counter += 1

    return candidate, path
