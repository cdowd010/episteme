"""Commands that write documents from the record."""
from __future__ import annotations

from pathlib import Path
import sys

import click

from ...adapters import CsvExporter, DirectorySink, JsonExporter, MarkdownProseSync
from ...adapters.pages import render_all
from ...config import build_context, prose_files
from ...controlplane.validate import ProjectValidator
from ...views.health import format_findings
from ...views.markdown import MarkdownRenderer, render_block
from ._shared import common_options, session
from .output import make_console, print_changes, print_findings, print_json


@click.command()
@click.option(
    "--output", "-o", type=click.Path(file_okay=False, path_type=Path),
    help="Folder to write to. Pages of the same name are replaced. "
    "Defaults to 'views' in the project's folder.",
)
@click.option("--force", is_flag=True, help="Write every page, also those that are up to date.")
@common_options
def render(output: Path | None, force: bool, workspace: Path, as_json: bool) -> None:
    """Write the graph as Markdown pages for people to read."""
    with session(workspace) as client:
        paths = build_context(workspace.resolve()).paths
        output = output or paths.views_dir
        written = render_all(
            client.gateway.graph, MarkdownRenderer(ProjectValidator()), output,
            cache_path=paths.cache_dir / "render.json", force=force,
        )
    print_changes(as_json, written, "Wrote", f"All pages in {output} are up to date")


@click.command()
@click.argument("directory", type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--format", "format_", type=click.Choice(["csv", "json"]), default="csv", show_default=True,
    help="One CSV table per kind of entity, or one JSON file.",
)
@common_options
def export(directory: Path, format_: str, workspace: Path, as_json: bool) -> None:
    """Export the graph to DIRECTORY, for spreadsheets and other tools.

    Files of the same name are replaced.
    """
    sink = DirectorySink(directory)
    with session(workspace) as client:
        exporter = CsvExporter() if format_ == "csv" else JsonExporter()
        sink.emit(exporter.export(client.gateway.graph))
    if as_json:
        print_json({"files": [str(path) for path in sink.written]})
    else:
        click.echo(f"Exported {len(sink.written)} file(s) to {directory}")


@click.command()
@click.option(
    "--check", is_flag=True,
    help="Change nothing, and exit with 1 if a block is out of date.",
)
@common_options
def prose(check: bool, workspace: Path, as_json: bool) -> None:
    """Bring the managed blocks in your own Markdown documents up to date.

    List the documents under 'prose' in episteme.toml, and mark a block with
    '<!-- episteme: predictions -->' and '<!-- /episteme -->'.
    """
    with session(workspace) as client:
        context = build_context(workspace.resolve())
        files = prose_files(context)
        if not files:
            raise ValueError("No documents to update: list them under 'prose' in episteme.toml")
        syncer = MarkdownProseSync(files, render_block, root=context.workspace)
        graph = client.gateway.graph
        if not check:
            updated = syncer.sync(graph)
        else:
            findings = syncer.verify(graph)
    if not check:
        print_changes(as_json, updated, "Updated", "All blocks are up to date")
        return
    if as_json:
        print_json({"findings": format_findings(findings)})
    elif findings:
        print_findings(make_console(), findings)
    else:
        click.echo("All blocks are up to date")
    if findings:
        sys.exit(1)
