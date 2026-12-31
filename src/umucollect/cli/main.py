from __future__ import annotations

from pathlib import Path

import typer
from rich import print
from rich.panel import Panel

from umucollect.config.env import load_dotenv
from umucollect.config.loader import load_project_config
from umucollect.pipeline.collect import collect_all_raw
from umucollect.pipeline.index import index_all
from umucollect.pipeline.media import download_all_media
from umucollect.pipeline.normalize import normalize_all
from umucollect.pipeline.sources import social_part
from umucollect.project import prepare_project

app = typer.Typer(help="UMUCollect: local-first data collection toolkit.")


def load_config_with_env(config_path: str):
    """Load project-local environment variables and the project YAML.

    The global callback loads the default .env file, usually from the repository
    root or from the current working directory. This helper additionally loads
    the .env file located next to the selected project YAML, if it exists.

    This allows each project to keep its own credentials in:

        /path/to/project/.env

    while sharing the same UMUCollect installation and virtual environment.
    """
    config_file = Path(config_path).resolve()
    project_env = config_file.parent / ".env"

    load_dotenv(project_env)

    return load_project_config(config_file)


@app.callback()
def main(
    env_file: str = typer.Option(
        ".env",
        "--env-file",
        help="Path to a local .env file with environment variables.",
    ),
):
    load_dotenv(env_file)


@app.command()
def version():
    """Show UMUCollect version."""
    typer.echo("umucollect 0.1.0")


@app.command()
def validate(
    config: str,
    show_sources: bool = typer.Option(
        False, "--show-sources", help="Print the sources, including those generated from accounts."
    ),
):
    """Validate a project YAML configuration."""
    project_config = load_config_with_env(config)

    if show_sources:
        import yaml

        sources = [
            source.model_dump(exclude_defaults=True) for source in project_config.sources
        ]
        typer.echo(yaml.safe_dump(sources, sort_keys=False, allow_unicode=True))

    print(
        Panel.fit(
            f"[bold green]Valid project config[/bold green]\n\n"
            f"Project: [bold]{project_config.project.id}[/bold]\n"
            f"Sources: [bold]{len(project_config.sources)}[/bold]\n"
            f"Exports: [bold]{len(project_config.exports)}[/bold]",
            title="UMUCollect",
        )
    )


cron_app = typer.Typer(help="Schedule a project with cron, from `schedules:` in its YAML.")
app.add_typer(cron_app, name="cron")


@cron_app.command("show")
def cron_show(config: str):
    """Print the crontab lines the project would install (nothing is changed)."""
    from umucollect.scheduler.cron import project_block

    block = project_block(load_config_with_env(config), config)
    typer.echo("\n".join(block) if block else "No schedules in the YAML: nothing to install.")


@cron_app.command("install")
def cron_install(config: str):
    """Install or update the project's lines in the user's crontab (the rest is kept)."""
    from umucollect.scheduler.cron import install

    project_config = load_config_with_env(config)
    block = install(project_config, config)
    if not block:
        typer.echo("No schedules in the YAML: the project has no lines in the crontab.")
        return
    typer.echo(f"Crontab updated for {project_config.project.id}:")
    typer.echo("\n".join(block))


@cron_app.command("remove")
def cron_remove(config: str):
    """Remove the project's lines from the user's crontab."""
    from umucollect.scheduler.cron import remove

    project_config = load_config_with_env(config)
    removed = remove(project_config)
    typer.echo(
        f"Removed {project_config.project.id} from the crontab."
        if removed
        else f"{project_config.project.id} had no lines in the crontab."
    )


@app.command()
def run(
    config: str,
    schedule: str | None = typer.Option(
        None, "--schedule", help="Collect only the sources of this schedule (schedules: in the YAML)."
    ),
):
    """Run all the steps of a project (pipeline.steps in the YAML)."""
    from umucollect.pipeline.run import StepFailed, run_pipeline

    project_config = load_config_with_env(config)
    steps = " -> ".join(project_config.pipeline.steps)
    which = f" (schedule {schedule})" if schedule else ""
    typer.echo(f"Running project {project_config.project.id}{which}: {steps}")

    try:
        problems = run_pipeline(project_config, echo=typer.echo, schedule=schedule)
    except StepFailed as error:
        typer.echo(f"STOPPED: {error}", err=True)
        raise typer.Exit(code=1)

    if problems:
        typer.echo("Finished with problems:", err=True)
        for problem in problems:
            typer.echo(f"   {problem}", err=True)
        raise typer.Exit(code=1)

    typer.echo("Finished: all steps OK")


@app.command()
def prepare(config: str):
    """Prepare local folders for a project YAML configuration."""
    project_config = load_config_with_env(config)
    paths = prepare_project(project_config)

    lines = [
        f"Project: [bold]{project_config.project.id}[/bold]",
        "",
        "[bold]Paths[/bold]",
    ]

    for key, path in paths.items():
        lines.append(f"- {key}: {path}")

    print(
        Panel.fit(
            "\n".join(lines),
            title="UMUCollect project prepared",
        )
    )


@app.command("collect")
def collect(
    config_path: str,
    source: str | None = typer.Option(
        None,
        "--source",
        "-s",
        help="Run only one source by id.",
    ),
):
    config = social_part(load_config_with_env(config_path))  # sites of news: `news`
    results = collect_all_raw(config, source_id=source)

    for result in results:
        if result.path:
            typer.echo(f"written: {result.path}")
        elif result.skipped:
            typer.echo(f"skipped {result.source_id}: {result.skipped}")
        else:
            typer.echo(f"ERROR {result.source_id}: {result.error}", err=True)

    if any(result.error for result in results):
        raise typer.Exit(code=1)


@app.command("normalize")
def normalize(
    config_path: str,
    run: str | None = typer.Option(
        None,
        "--run",
        "-r",
        help="Raw run id to normalize. Defaults to the latest run of each source.",
    ),
    all_sources: bool = typer.Option(
        False,
        "--all-sources",
        help="Also the raw data of sources no longer in the YAML (renamed, or of a platform in "
        "disabled_platforms).",
    ),
):
    """Normalize raw runs to accounts, posts and comments: normalized/<platform>/<run_id>/."""
    config = social_part(load_config_with_env(config_path))  # sites of news: `news`

    for name, counts in normalize_all(config, run_id=run, all_sources=all_sources).items():
        summary = ", ".join(f"{kind}={count}" for kind, count in counts.items())
        typer.echo(f"{name}: {summary}")


@app.command("index")
def index(
    config_path: str,
    platform: str | None = typer.Option(
        None,
        "--platform",
        "-p",
        help="Index only one platform.",
    ),
    run: str | None = typer.Option(
        None,
        "--run",
        "-r",
        help="Normalized run id to index. Defaults to the latest per platform.",
    ),
):
    """Load normalized records into the accounts, posts and comments tables."""
    config = social_part(load_config_with_env(config_path))  # sites of news: `news`

    for name, result in index_all(config, platform=platform, run_id=run).items():
        if isinstance(result, dict):
            result = ", ".join(
                f"{status}={count}"
                for status, count in sorted(result.items())
            )
            result = result or "no records"
        typer.echo(f"{name}: {result}")


@app.command("media")
def media(
    config_path: str,
    source: str | None = typer.Option(
        None,
        "--source",
        "-s",
        help="Run only one source by id.",
    ),
    run: str | None = typer.Option(
        None,
        "--run",
        "-r",
        help="Raw run id to read media URLs from. Defaults to the latest run.",
    ),
):
    """Download the media files referenced in the raw data and register them in SQLite."""
    config = social_part(load_config_with_env(config_path))  # sites of news: `news`
    results = download_all_media(config, source_id=source, run_id=run)

    for source_id, statuses in results.items():
        summary = ", ".join(
            f"{status}={count}"
            for status, count in sorted(statuses.items())
        )
        typer.echo(f"{source_id}: {summary or 'no media found'}")


@app.command("export")
def export(
    config_path: str,
    export_id: str | None = typer.Option(
        None, "--id", help="Run only this export of the YAML (default: all of them)."
    ),
    dataset: str | None = typer.Option(
        None,
        "--dataset",
        "-d",
        help="Ad-hoc export instead of the YAML: accounts, posts, comments, media or snapshots.",
    ),
    output_format: str = typer.Option("csv", "--format", "-f", help="Ad-hoc: csv or jsonl."),
    fields: str | None = typer.Option(
        None, "--fields", help="Ad-hoc: comma-separated dotted fields (text_raw,metrics.likes)."
    ),
    platform: list[str] | None = typer.Option(
        None, "--platform", "-p", help="Ad-hoc: only these platforms (repeatable)."
    ),
    account: list[str] | None = typer.Option(
        None, "--account", "-a", help="Ad-hoc: only these handles (repeatable)."
    ),
    since: str | None = typer.Option(
        None, "--since", help="Ad-hoc: collected since (yesterday, today, 7d or a date)."
    ),
    published_since: str | None = typer.Option(
        None, "--published-since", help="Ad-hoc: published since (posts and comments)."
    ),
    out: str | None = typer.Option(None, "--out", "-o", help="Ad-hoc: output file."),
):
    """Export data from the database to CSV or JSON Lines (exports: block of the YAML or ad hoc)."""
    from umucollect.config.schema import ExportConfig
    from umucollect.export import ExportError, run_export, run_exports
    from umucollect.pipeline.runs import new_run_id

    config = social_part(load_config_with_env(config_path))  # sites of news: `news`
    run_id = new_run_id()

    try:
        if dataset:
            adhoc = ExportConfig(
                id=f"{dataset}_export",
                format=output_format,
                dataset=dataset,
                path=out,
                fields=[field.strip() for field in fields.split(",")] if fields else None,
                filters={
                    "platforms": platform or None,
                    "accounts": account or None,
                    "since": since,
                    "published_since": published_since,
                },
            )
            results = [run_export(config, adhoc, run_id=run_id)]
        else:
            results = run_exports(config, run_id=run_id, export_id=export_id)
    except (ExportError, ValueError) as error:
        typer.echo(f"ERROR: {error}", err=True)
        raise typer.Exit(code=1)

    # Status messages go to stderr, so that `--out /dev/stdout` can be piped to other tools.
    if not results:
        typer.echo("No exports in the YAML (add an exports: block or use --dataset).", err=True)
    for result in results:
        typer.echo(f"{result.export_id}: {result.rows} rows -> {result.path}", err=True)



@app.command("news")
def news(
    config_path: str,
    summary: bool = typer.Option(
        False, "--summary", help="Only show what the news part has (no download)."
    ),
):
    """News of the project (`news:`): choose from the URLs of the shared crawler the ones that
    talk about the project, download them and index them in its news part."""
    import json

    from umucollect.pipeline.news import news_summary
    from umucollect.pipeline.run import STEPS
    from umucollect.pipeline.runs import new_run_id

    config = load_config_with_env(config_path)
    if not summary:
        result = STEPS["news"](config, new_run_id())
        for line in result.lines:
            typer.echo(line)
    typer.echo(json.dumps(news_summary(config), indent=2, ensure_ascii=False))


@app.command("stats")
def stats(
    config_path: str,
    output_format: str = typer.Option(
        "table", "--format", "-f", help="table (default), json (everything) or csv (main table)."
    ),
    since: str | None = typer.Option(
        None, "--since", help="What counts as new: yesterday (default), today, 7d or a date."
    ),
    by: str = typer.Option(
        "platform", "--by", help="Group the main table by platform, source or account."
    ),
    platform: list[str] | None = typer.Option(
        None, "--platform", "-p", help="Only these platforms (repeatable)."
    ),
    top: int = typer.Option(
        0, "--top", help="Also show the N posts and comments with most interaction."
    ),
    with_history: bool = typer.Option(
        False, "--history", help="Also show the values of each run over time."
    ),
    with_fields: bool = typer.Option(
        False, "--fields", help="Also show the % of records with each field."
    ),
):
    """Show what a project has collected: totals, new items, coverage, cost, evolution, top."""
    import json

    from umucollect.stats import compute_stats
    from umucollect.stats_view import print_stats, write_stats_csv

    if output_format not in ("table", "json", "csv"):
        raise typer.BadParameter("use table, json or csv", param_hint="--format")

    config = social_part(load_config_with_env(config_path))  # sites of news: `news`
    result = compute_stats(
        config,
        by=by,
        since=since,
        platforms=platform or None,
        top=top,
        with_history=with_history,
        with_fields=with_fields,
    )

    if output_format == "json":
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    elif output_format == "csv":
        write_stats_csv(result)
    else:
        print_stats(result)


if __name__ == "__main__":
    app()