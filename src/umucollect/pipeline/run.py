"""
`umucollect run`: execute the steps of `pipeline.steps` in the project YAML, in order.

    pipeline:
      steps: [collect, media, normalize, index]   # default

A source that fails in `collect` (e.g. an account that does not exist on that platform) is
reported and the run goes on with the other sources and the next steps; the run then ends as
"finished with problems". An unexpected error in any other step stops the run, so data is never
indexed half-way.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime

from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.io.json import read_json
from umucollect.pipeline.collect import collect_all_raw, payload_items
from umucollect.pipeline.index import index_all
from umucollect.pipeline.media import download_all_media
from umucollect.pipeline.normalize import normalize_all


class StepFailed(RuntimeError):
    def __init__(self, step: str, message: str):
        super().__init__(f"step {step!r} failed: {message}")
        self.step = step


def _summary(counts: dict) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "nothing"


def _error_items_note(path) -> str:
    """Describe the error items an Actor returned instead of data (e.g. a profile that does not
    exist), so they are visible in the run output."""
    errors = Counter(
        f"{item.get('error')}: {item.get('errorDescription') or ''}".rstrip(": ")
        for item in payload_items(read_json(path))
        if item.get("error")
    )
    if not errors:
        return ""
    return " (Actor returned " + "; ".join(f"{n}x {e}" for e, n in errors.items()) + ")"


def _collect(config: UMUCollectProjectConfig) -> tuple[list[str], list[str]]:
    lines, problems = [], []
    for result in collect_all_raw(config):
        if result.path:
            lines.append(
                f"{result.source_id}: written {result.path.name}{_error_items_note(result.path)}"
            )
        elif result.skipped:
            lines.append(f"{result.source_id}: skipped ({result.skipped})")
        else:
            lines.append(f"{result.source_id}: ERROR {result.error}")
            problems.append(f"collect {result.source_id}: {result.error}")
    return lines, problems


def _media(config: UMUCollectProjectConfig) -> tuple[list[str], list[str]]:
    lines = [f"{name}: {_summary(counts)}" for name, counts in download_all_media(config).items()]
    return lines, []


def _normalize(config: UMUCollectProjectConfig) -> tuple[list[str], list[str]]:
    lines = []
    for name, counts in normalize_all(config).items():
        lines.append(
            f"{name}: {_summary(counts)}" if isinstance(counts, dict) else f"{name}: {counts}"
        )
    return lines, []


def _index(config: UMUCollectProjectConfig) -> tuple[list[str], list[str]]:
    lines = [
        f"{name}: {_summary(result) if isinstance(result, dict) else result}"
        for name, result in index_all(config).items()
    ]
    return lines, []


STEPS: dict[str, Callable[[UMUCollectProjectConfig], tuple[list[str], list[str]]]] = {
    "collect": _collect,
    "media": _media,
    "normalize": _normalize,
    "index": _index,
}


def run_pipeline(
    config: UMUCollectProjectConfig,
    *,
    echo: Callable[[str], None] = print,
) -> list[str]:
    """Run every step of the project pipeline.

    Returns the problems that did not stop the run (sources that failed in `collect`).
    Raises StepFailed when a step fails unexpectedly.
    """
    problems: list[str] = []

    for step in config.pipeline.steps:
        started = datetime.now(UTC)
        echo(f"== {step} (started {started.isoformat(timespec='seconds')})")

        try:
            lines, step_problems = STEPS[step](config)
        except Exception as error:
            raise StepFailed(step, f"{type(error).__name__}: {error}") from error

        for line in lines:
            echo(f"   {line}")

        problems.extend(step_problems)
        seconds = (datetime.now(UTC) - started).total_seconds()
        echo(f"   done in {seconds:.0f} s")

    return problems
