"""
Cron from the project YAML: `umucollect cron show|install|remove <yaml>`.

    schedules:                      # name -> cron expression (server time)
      twice_daily: "0 8,20 * * *"
      noon: "0 12 * * *"
    schedule: twice_daily           # default schedule of every source
    account_defaults:
      schedule_by_platform: {youtube: noon}   # optional, per platform
    queries:
      - {id: q29n, terms: ["29N"], schedule: noon}   # optional, per query

Each schedule used by some source becomes one line of the user's crontab, which runs
`scripts/umucollect-cronjob.sh <yaml> --schedule <name>` (log in `<base>/logs/`). The lines of a project
live in a block between two marker comments; `install` replaces only that block (the rest of the
crontab is kept as it is) and `remove` deletes it. Running `install` twice gives the same crontab.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from umucollect.config.schema import UMUCollectProjectConfig

REPO_DIR = Path(__file__).resolve().parents[3]
CRON_SCRIPT = REPO_DIR / "scripts" / "umucollect-cronjob.sh"


class CronError(RuntimeError):
    """The crontab cannot be read or written."""


def _markers(project_id: str) -> tuple[str, str]:
    return f"# >>> umucollect {project_id}", f"# <<< umucollect {project_id}"


def cron_lines(config: UMUCollectProjectConfig, config_path: str | Path) -> list[str]:
    """One crontab line per schedule used by at least one source, in `schedules:` order."""
    config_file = Path(config_path).resolve()
    cron_log = Path(config.paths.base) / "logs" / "cron.log"
    used = {source.schedule for source in config.sources}
    return [
        f"{' '.join(expression.split())} {CRON_SCRIPT} {config_file} --schedule {name} "
        f">> {cron_log} 2>&1"
        for name, expression in config.schedules.items()
        if name in used
    ]


def project_block(config: UMUCollectProjectConfig, config_path: str | Path) -> list[str]:
    """The project's block for the crontab (markers included); empty without schedules."""
    lines = cron_lines(config, config_path)
    if not lines:
        return []
    begin, end = _markers(config.project.id)
    note = f"{begin} (from {Path(config_path).resolve()}; edit the YAML, not these lines)"
    return [note, *lines, end]


def replace_block(crontab: str, project_id: str, block: list[str]) -> str:
    """The crontab with the project's block replaced by `block` (added at the end if it was not
    there, removed if `block` is empty). Every other line is kept as it is."""
    begin, end = _markers(project_id)
    lines = crontab.splitlines()
    starts = [n for n, line in enumerate(lines) if line.startswith(begin)]

    if starts:
        start = starts[0]
        stop = next((n for n in range(start, len(lines)) if lines[n].startswith(end)), None)
        if stop is None:
            raise CronError(f"The crontab has {begin!r} without {end!r}: fix it by hand")
        lines = lines[:start] + block + lines[stop + 1 :]
    elif block:
        lines = [*lines, *block]

    return "\n".join(lines) + "\n" if lines else ""


Runner = Callable[..., subprocess.CompletedProcess]


def read_crontab(run: Runner = subprocess.run) -> str:
    result = run(["crontab", "-l"], capture_output=True, text=True)
    if result.returncode != 0:
        if "no crontab" in (result.stderr or ""):
            return ""
        raise CronError(f"crontab -l failed: {result.stderr.strip()}")
    return result.stdout


def write_crontab(text: str, run: Runner = subprocess.run) -> None:
    result = run(["crontab", "-"], input=text, capture_output=True, text=True)
    if result.returncode != 0:
        raise CronError(f"crontab - failed: {result.stderr.strip()}")


def install(
    config: UMUCollectProjectConfig, config_path: str | Path, run: Runner = subprocess.run
) -> list[str]:
    """Install (or update) the project's block; returns its lines."""
    block = project_block(config, config_path)
    if block:
        # cron opens `>> <base>/logs/cron.log` before running anything: the folder must exist.
        (Path(config.paths.base) / "logs").mkdir(parents=True, exist_ok=True)
    write_crontab(replace_block(read_crontab(run), config.project.id, block), run)
    return block


def remove(config: UMUCollectProjectConfig, run: Runner = subprocess.run) -> bool:
    """Remove the project's block; returns whether there was one."""
    crontab = read_crontab(run)
    begin, _ = _markers(config.project.id)
    if not any(line.startswith(begin) for line in crontab.splitlines()):
        return False
    write_crontab(replace_block(crontab, config.project.id, []), run)
    return True
