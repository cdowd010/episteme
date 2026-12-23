"""The ``episteme`` command and its subcommands.

No command changes the research record, except for ``snapshot load``. Recording
research is done through the Python API or the MCP server.

Exit codes: 0 when all is well, 1 when there are CRITICAL findings (or, for
``prose --check``, blocks out of date), 2 when the command could not do its work.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
import json
from pathlib import Path
import sys

import click
from rich.console import Console
from rich.table import Table
from rich.text import Text

from ... import __version__
from ...adapters import CsvExporter, DirectorySink, JsonExporter, MarkdownProseSync
from ...client import EpistemeClient, EpistemeClientError, connect
from ...config import build_context, prose_files, validate_workspace
from ...controlplane.export import export as export_graph
from ...controlplane.gateway import RESOURCE_SPECS
from ...controlplane.prose import sync_prose, verify_prose_sync
from ...controlplane.render import render_all
from ...controlplane.validate import ProjectValidator
from ...epistemic.types import Finding
from ...views.health import (
    HealthReport,
    format_findings,
    format_health_dict,
    summarize_findings,
)
from ...views.markdown import MarkdownRenderer, render_block
from ...views.status import format_status_dict, get_status

_STYLES = {
    "CRITICAL": "bold red",
    "WARNING": "yellow",
    "WARNINGS": "yellow",
    "INFO": "dim",
    "HEALTHY": "green",
}


class _CannotRun(click.ClickException):
    """The command could not do its work. Not a statement about the graph."""

    exit_code = 2


def _common_options(command: Callable) -> Callable:
    """Add the options every command takes."""
    command = click.option(
        "--json", "as_json", is_flag=True, help="Print JSON instead of text."
    )(command)
    return click.option(
        "--workspace", "-w",
        type=click.Path(exists=True, file_okay=False, path_type=Path),
        default=".",
        help="Folder holding the project. Defaults to the current one.",
    )(command)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="episteme")
def cli() -> None:
    """Inspect and audit a research graph, and write documents from it.

    Exit codes: 0 when all is well, 1 when there are CRITICAL findings or
    'prose --check' finds a block out of date, 2 when the command could not run.
    """


# ── Inspection ───────────────────────────────────────────────────


@cli.command()
@_common_options
def health(workspace: Path, as_json: bool) -> None:
    """Give the overall verdict, and what is CRITICAL."""
    with _session(workspace) as client:
        report = summarize_findings(client.validate())
    if as_json:
        _print_json(format_health_dict(report))
    else:
        console = _console()
        _print_verdict(console, report)
        _print_findings(console, report.findings[:report.critical_count])
    _exit_for(report)


@cli.command()
@_common_options
def validate(workspace: Path, as_json: bool) -> None:
    """Run every check and list all findings."""
    with _session(workspace) as client:
        report = summarize_findings(client.validate())
    if as_json:
        _print_json(format_health_dict(report))
    else:
        console = _console()
        _print_findings(console, report.findings)
        _print_verdict(console, report)
    _exit_for(report)


@cli.command()
@_common_options
def status(workspace: Path, as_json: bool) -> None:
    """Summarize what the graph holds and where evidence is missing."""
    with _session(workspace) as client:
        summary = format_status_dict(get_status(
            client.gateway.graph,
            project_name=workspace.resolve().name,
            location=str(workspace.resolve()),
            health_summary=summarize_findings(client.validate()).overall,
        ))
    if as_json:
        _print_json(summary)
    else:
        _print_status(_console(), summary)


# ── Documents ────────────────────────────────────────────────────


@cli.command()
@click.option(
    "--output", "-o", type=click.Path(file_okay=False, path_type=Path),
    help="Folder to write to. Pages of the same name are replaced. "
    "Defaults to 'views' in the project's folder.",
)
@click.option("--force", is_flag=True, help="Write every page, also those that are up to date.")
@_common_options
def render(output: Path | None, force: bool, workspace: Path, as_json: bool) -> None:
    """Write the graph as Markdown pages for people to read."""
    with _session(workspace) as client:
        paths = build_context(workspace.resolve()).paths
        output = output or paths.views_dir
        written = render_all(
            client.gateway.graph, MarkdownRenderer(ProjectValidator()), output,
            cache_path=paths.cache_dir / "render.json", force=force,
        )
    _print_changes(as_json, written, "Wrote", f"All pages in {output} are up to date")


@cli.command()
@click.argument("directory", type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--format", "format_", type=click.Choice(["csv", "json"]), default="csv", show_default=True,
    help="One CSV table per kind of entity, or one JSON file.",
)
@_common_options
def export(directory: Path, format_: str, workspace: Path, as_json: bool) -> None:
    """Export the graph to DIRECTORY, for spreadsheets and other tools.

    Files of the same name are replaced.
    """
    sink = DirectorySink(directory)
    with _session(workspace) as client:
        exporter = CsvExporter() if format_ == "csv" else JsonExporter()
        export_graph(client.gateway.graph, exporter, sink)
    if as_json:
        _print_json({"files": [str(path) for path in sink.written]})
    else:
        click.echo(f"Exported {len(sink.written)} file(s) to {directory}")


@cli.command()
@click.option(
    "--check", is_flag=True,
    help="Change nothing, and exit with 1 if a block is out of date.",
)
@_common_options
def prose(check: bool, workspace: Path, as_json: bool) -> None:
    """Bring the managed blocks in your own Markdown documents up to date.

    List the documents under 'prose' in episteme.toml, and mark a block with
    '<!-- episteme: predictions -->' and '<!-- /episteme -->'.
    """
    with _session(workspace) as client:
        context = build_context(workspace.resolve())
        files = prose_files(context)
        if not files:
            raise ValueError("No documents to update: list them under 'prose' in episteme.toml")
        syncer = MarkdownProseSync(files, render_block, root=context.workspace)
        graph = client.gateway.graph
        if not check:
            updated = sync_prose(graph, syncer)
        else:
            findings = verify_prose_sync(graph, syncer)
    if not check:
        _print_changes(as_json, updated, "Updated", "All blocks are up to date")
        return
    if as_json:
        _print_json({"findings": format_findings(findings)})
    elif findings:
        _print_findings(_console(), findings)
    else:
        click.echo("All blocks are up to date")
    if findings:
        sys.exit(1)


# ── Snapshots ────────────────────────────────────────────────────


@cli.group()
def snapshot() -> None:
    """Keep named copies of the graph, and go back to them."""


@snapshot.command("save")
@click.argument("label")
@click.option("--overwrite", is_flag=True, help="Replace a snapshot of the same name.")
@_common_options
def snapshot_save(label: str, overwrite: bool, workspace: Path, as_json: bool) -> None:
    """Keep the current graph under LABEL."""
    with _session(workspace) as client:
        client.save_snapshot(label, overwrite=overwrite)
    if as_json:
        _print_json({"saved": label})
    else:
        click.echo(f"Saved snapshot {label!r}")


@snapshot.command("load")
@click.argument("label")
@_common_options
def snapshot_load(label: str, workspace: Path, as_json: bool) -> None:
    """Go back to the snapshot LABEL.

    The graph as it is now is kept as a snapshot first, so that this can be
    undone.
    """
    with _session(workspace) as client:
        backup = client.load_snapshot(label)
    if as_json:
        _print_json({"loaded": label, "backup": backup})
    else:
        click.echo(f"Loaded snapshot {label!r}")
        click.echo(f"The previous graph is kept as {backup!r}")


@snapshot.command("list")
@_common_options
def snapshot_list(workspace: Path, as_json: bool) -> None:
    """List all snapshots, oldest first."""
    with _session(workspace) as client:
        labels = client.list_snapshots()
    if as_json:
        _print_json({"snapshots": labels})
    else:
        click.echo("\n".join(labels) if labels else "No snapshots yet")


# ── Session ──────────────────────────────────────────────────────


@contextmanager
def _session(workspace: Path) -> Iterator[EpistemeClient]:
    """Open the graph of an existing workspace, saving any change at the end.

    An absent project is an error here. Taking it for an empty graph would
    report a mistyped path as healthy.
    """
    workspace = workspace.resolve()
    try:
        missing = validate_workspace(build_context(workspace))
        if missing:
            raise _CannotRun(
                "\n".join(f.message for f in missing)
                + "\nRun this from the project's folder, or name it with --workspace"
            )
        with connect(workspace=workspace) as client:
            yield client
    except (EpistemeClientError, OSError, ValueError) as exc:
        raise _CannotRun(str(exc)) from exc


def _exit_for(report: HealthReport) -> None:
    if report.critical_count:
        sys.exit(1)


# ── Output ───────────────────────────────────────────────────────


def _console() -> Console:
    return Console(highlight=False)


def _print_json(data: object) -> None:
    click.echo(json.dumps(data, indent=2, ensure_ascii=False))


# Text from the graph is always wrapped in Text. As a plain string, Rich would
# read "[...]" in it as markup and drop it from the output.


def _print_findings(console: Console, findings: list[Finding]) -> None:
    table = Table(box=None, show_header=False, pad_edge=False)
    table.add_column(no_wrap=True)
    table.add_column(overflow="fold")
    table.add_column(overflow="fold")
    for f in findings:
        severity = f.severity.name
        table.add_row(Text(severity, _STYLES[severity]), Text(f.source), Text(f.message))
    if findings:
        console.print(table)


def _print_changes(
    as_json: bool, changed: Mapping[str, object], verb: str, nothing: str
) -> None:
    """Report which of several things were changed."""
    done = [name for name, was_changed in changed.items() if was_changed]
    if as_json:
        _print_json({
            "changed": done, "unchanged": [name for name in changed if name not in done]
        })
    else:
        click.echo("\n".join(f"{verb} {name}" for name in done) or nothing)


def _print_verdict(console: Console, report: HealthReport) -> None:
    console.print(
        Text(report.overall, _STYLES[report.overall]),
        f"({report.critical_count} critical, {report.warning_count} warning, "
        f"{report.info_count} info)",
    )


def _print_status(console: Console, summary: dict) -> None:
    metrics = summary["metrics"]
    predictions = metrics["predictions"]
    health_summary = summary["health_summary"]
    console.print(Text(summary["project_name"], "bold"), Text(health_summary, _STYLES[health_summary]))
    console.print(Text(summary["location"], "dim"))
    console.print()

    table = Table(box=None, show_header=False, pad_edge=False)
    table.add_column()
    table.add_column(justify="right")
    table.add_column(overflow="fold")
    by_status = ", ".join(f"{n} {name}" for name, n in sorted(predictions["by_status"].items()))
    for resource, spec in RESOURCE_SPECS.items():
        label = spec.collection_attr.replace("_", " ").capitalize()
        if resource == "prediction":
            table.add_row(label, str(predictions["total"]), by_status)
        else:
            table.add_row(label, str(metrics[f"{resource}_count"]), "")
    console.print(table)
    console.print()

    console.print(
        "Fully specified predictions confirmed: "
        f"{predictions['tier_a_confirmed']} of {predictions['tier_a_total']}"
    )
    for label, ids in (
        ("Stressed predictions", predictions["stressed"]),
        ("Quantitative hypotheses without a prediction",
         metrics["uncovered_quantitative_hypotheses"]),
        ("Empirical assumptions without a falsifiable consequence",
         metrics["empirical_assumptions_without_consequence"]),
    ):
        if ids:
            console.print(Text(f"{label}: {', '.join(ids)}"))


__all__ = ["cli"]
