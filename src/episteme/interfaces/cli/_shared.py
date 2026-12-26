"""What every command needs: its options, the project it works on, and its way to fail."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
import subprocess
from typing import Any

import click

from ...client import EpistemeClient, EpistemeClientError, Workspace, connect
from ...config import build_context, validate_workspace
from ...controlplane.gateway import GatewayResult


class CannotRun(click.ClickException):
    """The command could not do its work. Not a statement about the graph."""

    exit_code = 2


def common_options(command: Callable) -> Callable:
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


by_option = click.option(
    "--by", "agent_id", envvar="EPISTEME_AGENT_ID", metavar="NAME",
    help="Who is doing this, for the log. Also read from EPISTEME_AGENT_ID.",
)


@contextmanager
def session(workspace: Path, agent_id: str | None = None) -> Iterator[EpistemeClient]:
    """Open the graph of an existing workspace, saving any change at the end.

    An absent project is an error here. Taking it for an empty graph would
    report a mistyped path as healthy.
    """
    workspace = workspace.resolve()
    try:
        missing = validate_workspace(build_context(workspace))
        if missing:
            raise CannotRun(
                "\n".join(f.message for f in missing)
                + "\nRun this from the project's folder, name it with --workspace, or start "
                "a project with 'episteme init'"
            )
        with connect(workspace=workspace, agent_id=agent_id) as client:
            yield client
    except (EpistemeClientError, OSError, ValueError) as exc:
        raise CannotRun(str(exc)) from exc


@contextmanager
def stored_files(workspace: Path) -> Iterator[Workspace]:
    """Work on the stored files, which may be in no state to be opened."""
    try:
        yield Workspace(workspace.resolve())
    except (OSError, ValueError) as exc:
        raise CannotRun(str(exc)) from exc


def require(result: GatewayResult) -> Mapping[str, Any]:
    """Return what the gateway found or did, or say why it did not."""
    if result.status != "ok":
        raise ValueError(result.message)
    return result.data


def git_name(workspace: Path) -> str | None:
    """Return git's user.name for the workspace, if git knows one."""
    try:
        done = subprocess.run(
            ["git", "config", "user.name"], cwd=workspace, capture_output=True, text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None
