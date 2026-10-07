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
def validate(config: str):
    """Validate a project YAML configuration."""
    project_config = load_config_with_env(config)

    print(
        Panel.fit(
            f"[bold green]Valid project config[/bold green]\n\n"
            f"Project: [bold]{project_config.project.id}[/bold]\n"
            f"Sources: [bold]{len(project_config.sources)}[/bold]\n"
            f"Exports: [bold]{len(project_config.exports)}[/bold]",
            title="UMUCollect",
        )
    )


@app.command()
def run(config: str):
    """Run all the steps of a project (pipeline.steps in the YAML)."""
    from umucollect.pipeline.run import StepFailed, run_pipeline

    project_config = load_config_with_env(config)
    steps = " -> ".join(project_config.pipeline.steps)
    typer.echo(f"Running project {project_config.project.id}: {steps}")

    try:
        problems = run_pipeline(project_config, echo=typer.echo)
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
    config = load_config_with_env(config_path)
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
):
    """Normalize raw runs to accounts, posts and comments: normalized/<platform>/<run_id>/."""
    config = load_config_with_env(config_path)

    for name, counts in normalize_all(config, run_id=run).items():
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
    config = load_config_with_env(config_path)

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
    config = load_config_with_env(config_path)
    results = download_all_media(config, source_id=source, run_id=run)

    for source_id, statuses in results.items():
        summary = ", ".join(
            f"{status}={count}"
            for status, count in sorted(statuses.items())
        )
        typer.echo(f"{source_id}: {summary or 'no media found'}")


if __name__ == "__main__":
    app()