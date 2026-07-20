import typer
from rich import print
from rich.panel import Panel

from umucollect.config.loader import load_project_config
from umucollect.config.paths import resolve_project_paths
from umucollect.config.env import load_dotenv
from umucollect.project import prepare_project
from umucollect.pipeline.collect import collect_all_raw
from umucollect.pipeline.normalize import normalize_all
from umucollect.pipeline.index import index_all

app = typer.Typer(help="UMUCollect: local-first data collection toolkit.")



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
    project_config = load_project_config(config)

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
    """Run a collection project."""
    project_config = load_project_config(config)
    typer.echo(f"Running project: {project_config.project.id}")


@app.command()
def prepare(config: str):
    """Prepare local folders for a project YAML configuration."""
    project_config = load_project_config(config)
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
    config = load_project_config(config_path)
    paths = collect_all_raw(config, source_id=source)

    for path in paths:
        typer.echo(f"written: {path}")


@app.command("normalize")
def normalize(
    config_path: str,
    source: str | None = typer.Option(
        None,
        "--source",
        "-s",
        help="Run only one source by id.",
    ),
):
    config = load_project_config(config_path)
    paths = normalize_all(config, source_id=source)

    for path in paths:
        typer.echo(f"written: {path}")


@app.command("index")
def index(
    config_path: str,
    source: str | None = typer.Option(
        None,
        "--source",
        "-s",
        help="Run only one source by id.",
    ),
):
    config = load_project_config(config_path)
    total = index_all(config, source_id=source)

    typer.echo(f"indexed: {total} items")


if __name__ == "__main__":
    app()
    


