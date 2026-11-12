"""
`umucollect run`: execute the steps of `pipeline.steps` in the project YAML, in order.

    pipeline:
      steps: [collect, media, normalize, index]   # default; `export` can be added

A source that fails in `collect` (e.g. an account that does not exist on that platform) is
reported and the run goes on with the other sources and the next steps; the run then ends as
"finished with problems". An unexpected error in any other step stops the run, so data is never
indexed half-way.

Every run writes a manifest, `{rrss}/manifests/<run_id>.json` (`{rrss}` is `{base}` by default),
whatever its outcome: steps, durations, problems, and per source what was collected and what it
cost in Apify.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from umucollect.config.paths import manifests_dir
from umucollect.config.schema import UMUCollectProjectConfig
from umucollect.export import run_exports
from umucollect.io.json import read_json, write_json
from umucollect.pipeline.collect import apify_runs, collect_all_raw, payload_items, uses_apify
from umucollect.pipeline.index import index_all
from umucollect.pipeline.media import download_all_media
from umucollect.pipeline.normalize import normalize_all
from umucollect.pipeline.runs import new_run_id


class StepFailed(RuntimeError):
    def __init__(self, step: str, message: str):
        super().__init__(f"step {step!r} failed: {message}")
        self.step = step


@dataclass
class StepResult:
    lines: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


def _summary(counts: dict) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "nothing"


def _error_items(payload: dict[str, Any]) -> Counter:
    """Error items an Actor returned instead of data (e.g. a profile that does not exist)."""
    return Counter(
        f"{item.get('error')}: {item.get('errorDescription') or ''}".rstrip(": ")
        for item in payload_items(payload)
        if item.get("error")
    )


def run_cost(runs: list[dict[str, Any]]) -> float | None:
    """Total cost in USD of some Apify runs; None if none of them has a known cost."""
    costs = [run.get("usageTotalUsd") for run in runs if run.get("usageTotalUsd") is not None]
    return round(sum(costs), 6) if costs else None


def _collect(config: UMUCollectProjectConfig, run_id: str) -> StepResult:
    result = StepResult(details={"sources": []})
    sources = {source.id: source for source in config.sources}

    for collected in collect_all_raw(config, run_id=run_id):
        source = {"source_id": collected.source_id}
        # Sources that do not go through Apify (e.g. the YouTube API) cost nothing per result.
        free = collected.source_id in sources and not uses_apify(sources[collected.source_id])

        if collected.path:
            payload = read_json(collected.path)
            errors = _error_items(payload)
            runs = apify_runs(payload)
            source.update(
                status="written",
                raw_file=collected.path.name,
                items=len(payload_items(payload)),
                error_items=dict(errors),
                apify_runs=runs,
                cost_usd=0.0 if free else run_cost(runs),
            )
            note = (
                " (Actor returned " + "; ".join(f"{n}x {e}" for e, n in errors.items()) + ")"
                if errors
                else ""
            )
            result.lines.append(f"{collected.source_id}: written {collected.path.name}{note}")
        elif collected.skipped:
            source.update(status="skipped", reason=collected.skipped)
            result.lines.append(f"{collected.source_id}: skipped ({collected.skipped})")
        else:
            runs = [collected.failed_run] if collected.failed_run else []
            source.update(
                status="error", error=collected.error, apify_runs=runs, cost_usd=run_cost(runs)
            )
            result.lines.append(f"{collected.source_id}: ERROR {collected.error}")
            result.problems.append(f"collect {collected.source_id}: {collected.error}")

        result.details["sources"].append(source)

    known = [s["cost_usd"] for s in result.details["sources"] if s.get("cost_usd") is not None]
    cost = round(sum(known), 6) if known else None
    result.details["cost_usd"] = cost
    if cost is not None:
        result.lines.append(f"Apify cost of this run: {cost:.4f} USD")

    return result


def _media(config: UMUCollectProjectConfig, run_id: str) -> StepResult:
    counts = download_all_media(config)
    return StepResult(
        lines=[f"{name}: {_summary(values)}" for name, values in counts.items()],
        details={name: dict(values) for name, values in counts.items()},
    )


def _this_run(config: UMUCollectProjectConfig, run_id: str) -> str | None:
    """The run to normalize and index: the one just collected, so that platforms not collected
    now (turned off with disabled_platforms, failed, or with nothing new) are not processed
    again every run; when they are collected again, their data has this run id and goes in as
    usual. Without a `collect` step, the latest run of each source (as before)."""
    return run_id if "collect" in config.pipeline.steps else None


def _normalize(config: UMUCollectProjectConfig, run_id: str) -> StepResult:
    counts = normalize_all(config, run_id=_this_run(config, run_id))
    return StepResult(
        lines=[
            f"{name}: {_summary(values)}" if isinstance(values, dict) else f"{name}: {values}"
            for name, values in counts.items()
        ],
        details=counts,
    )


def _index(config: UMUCollectProjectConfig, run_id: str) -> StepResult:
    results = index_all(config, run_id=_this_run(config, run_id))
    return StepResult(
        lines=[
            f"{name}: {_summary(values) if isinstance(values, dict) else values}"
            for name, values in results.items()
        ],
        details=results,
    )


def _export(config: UMUCollectProjectConfig, run_id: str) -> StepResult:
    if not config.exports:
        return StepResult(lines=["no exports in the YAML"])
    results = run_exports(config, run_id=run_id)
    return StepResult(
        lines=[f"{result.export_id}: {result.rows} rows -> {result.path}" for result in results],
        details={
            result.export_id: {"rows": result.rows, "path": str(result.path)} for result in results
        },
    )


STEPS: dict[str, Callable[[UMUCollectProjectConfig, str], StepResult]] = {
    "collect": _collect,
    "media": _media,
    "normalize": _normalize,
    "index": _index,
    "export": _export,
}


def manifest_path(config: UMUCollectProjectConfig, run_id: str) -> Path:
    return manifests_dir(config) / f"{run_id}.json"


def run_pipeline(
    config: UMUCollectProjectConfig,
    *,
    echo: Callable[[str], None] = print,
    run_id: str | None = None,
    schedule: str | None = None,
) -> list[str]:
    """Run every step of the project pipeline and write its manifest.

    With `schedule` (a name of `schedules:` in the YAML, as cron runs it), `collect` only
    collects the sources of that schedule; the other steps work as always (on the latest run of
    every source and platform).

    Returns the problems that did not stop the run (sources that failed in `collect`).
    Raises StepFailed when a step fails unexpectedly (the manifest is written anyway).
    """
    run_id = run_id or new_run_id()
    collect_config = config
    if schedule is not None:
        collect_config = config.model_copy(update={"sources": config.sources_of_schedule(schedule)})
    started_run = datetime.now(UTC)
    problems: list[str] = []
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "project_id": config.project.id,
        "schedule": schedule,
        "started_at": started_run.isoformat(),
        "steps": [],
    }

    try:
        for step in config.pipeline.steps:
            started = datetime.now(UTC)
            echo(f"== {step} (started {started.isoformat(timespec='seconds')})")
            record: dict[str, Any] = {"step": step, "started_at": started.isoformat()}
            manifest["steps"].append(record)

            try:
                result = STEPS[step](collect_config if step == "collect" else config, run_id)
            except Exception as error:
                record.update(status="failed", error=f"{type(error).__name__}: {error}")
                raise StepFailed(step, f"{type(error).__name__}: {error}") from error

            for line in result.lines:
                echo(f"   {line}")

            problems.extend(result.problems)
            seconds = (datetime.now(UTC) - started).total_seconds()
            record.update(
                status="ok",
                seconds=round(seconds, 1),
                summary=result.lines,
                problems=result.problems,
                details=result.details,
            )
            echo(f"   done in {seconds:.0f} s")

        manifest["status"] = "problems" if problems else "ok"
        return problems

    except StepFailed:
        manifest["status"] = "stopped"
        raise

    finally:
        finished = datetime.now(UTC)
        collect_step = next((s for s in manifest["steps"] if s["step"] == "collect"), None)
        manifest.update(
            finished_at=finished.isoformat(),
            seconds=round((finished - started_run).total_seconds(), 1),
            problems=problems,
            cost_usd=(collect_step or {}).get("details", {}).get("cost_usd"),
        )
        write_json(manifest_path(config, run_id), manifest)
