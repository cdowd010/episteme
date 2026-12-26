"""Commands that look after the stored files: their history, their place, and copies of them."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import re
import sys

import click
from rich.text import Text

from ._shared import by_option, common_options, session, stored_files
from .output import make_console, print_json, shown


@click.command()
@click.option("--prefer", type=click.Choice(["ours", "theirs"]),
              help="Which side to follow where both changed the same field.")
@by_option
@common_options
def merge(prefer: str | None, agent_id: str | None, workspace: Path, as_json: bool) -> None:
    """Combine two versions of a project after a git merge.

    Run this when git reports a conflict in the project's data folder, or when
    'validate' says that separate histories were brought together. Then add the
    files and commit. 'ours' is the branch you merged into.

    Exits with 1, and changes nothing, if a field needs a decision.
    """
    with stored_files(workspace) as stored:
        report = stored.merge(prefer=prefer, agent_id=agent_id)
    if as_json:
        print_json(asdict(report))
    elif report.merged:
        click.echo("Merged")
        for key, new in report.renamed.items():
            click.echo(f"  {key.replace('/', ' ', 1)} was registered on both sides: "
                       f"theirs is now {new}")
        for key in report.kept:
            click.echo(f"  kept {key.replace('/', ' ', 1)}, which one side removed "
                       f"and the other still uses")
        click.echo("Run 'episteme validate' to see whether the two fit together")
    else:
        console = make_console()
        console.print("Both sides changed these fields. Choose with --prefer, or change one side")
        for conflict in report.conflicts:
            console.print(Text(f"{conflict.entity.replace('/', ' ', 1)}, {conflict.field}", "bold"))
            console.print(Text(f"  ours:   {shown(conflict.ours)}"))
            console.print(Text(f"  theirs: {shown(conflict.theirs)}"))
    if not report.merged:
        sys.exit(1)


@click.command()
@click.option("--keep", type=click.Choice(["graph", "log"]), required=True,
              help="'graph' accepts the changes and logs them, 'log' undoes them.")
@click.option("--reason", default="", help="Why the changes are right. Needed to accept them.")
@by_option
@common_options
def reconcile(
    keep: str, reason: str, agent_id: str | None, workspace: Path, as_json: bool
) -> None:
    """Settle a difference between the graph and the log.

    'validate' reports one when what is stored was changed outside Episteme.
    """
    with stored_files(workspace) as stored:
        changed = stored.reconcile(keep, reason=reason, agent_id=agent_id)
    if as_json:
        print_json({"changed": changed})
    elif changed:
        done = "Accepted and logged the changes to" if keep == "graph" else "Undid the changes to"
        click.echo(f"{done} {len(changed)} entities")
    else:
        click.echo("The graph and the log already agree")


@click.command()
@click.argument("storage")
@common_options
def move(storage: str, workspace: Path, as_json: bool) -> None:
    """Move the record, with its log, to another STORAGE.

    That is 'files', 'sqlite', 'sqlite:PATH', or 'postgresql://...'. For a
    password, write ${NAME} (in single quotes) to have it read from an
    environment variable. The settings then name the new storage. What is in the
    old one stays there, and is no longer used.
    """
    with stored_files(workspace) as stored:
        stored.move_to(storage)
    if as_json:
        print_json({"storage": storage})
    else:
        click.echo(f"Moved the record to {storage}, and set that in episteme.toml")
    if re.search(r"://[^/@:]*:(?!\$\{)[^/@]+@|[?&]password=(?!\$\{)[^&]", storage):
        click.echo(
            "The password is now in episteme.toml for all to see. To keep it out of git, put it "
            "in an environment variable, and write ${NAME} there in its place", err=True,
        )


@click.group()
def snapshot() -> None:
    """Keep named copies of the graph, and go back to them."""


@snapshot.command("save")
@click.argument("label")
@click.option("--overwrite", is_flag=True, help="Replace a snapshot of the same name.")
@common_options
def snapshot_save(label: str, overwrite: bool, workspace: Path, as_json: bool) -> None:
    """Keep the current graph under LABEL."""
    with session(workspace) as client:
        client.save_snapshot(label, overwrite=overwrite)
    if as_json:
        print_json({"saved": label})
    else:
        click.echo(f"Saved snapshot {label!r}")


@snapshot.command("load")
@click.argument("label")
@common_options
def snapshot_load(label: str, workspace: Path, as_json: bool) -> None:
    """Go back to the snapshot LABEL.

    The graph as it is now is kept as a snapshot first, so that this can be
    undone.
    """
    with session(workspace) as client:
        backup = client.load_snapshot(label)
    if as_json:
        print_json({"loaded": label, "backup": backup})
    else:
        click.echo(f"Loaded snapshot {label!r}")
        click.echo(f"The previous graph is kept as {backup!r}")


@snapshot.command("list")
@common_options
def snapshot_list(workspace: Path, as_json: bool) -> None:
    """List all snapshots, oldest first."""
    with session(workspace) as client:
        labels = client.list_snapshots()
    if as_json:
        print_json({"snapshots": labels})
    else:
        click.echo("\n".join(labels) if labels else "No snapshots yet")
