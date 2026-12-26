"""``init``: a new project, and an agent that works on it."""
from __future__ import annotations

from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import sys

import click

from ._shared import CannotRun, stored_files


@click.command()
@click.argument("directory", type=click.Path(file_okay=False, path_type=Path), default=".")
@click.option("--claude", is_flag=True,
              help="Also let Claude Code work on the project, through .mcp.json.")
def init(directory: Path, claude: bool) -> None:
    """Set up a project in DIRECTORY, or in the current one.

    Creates the settings file, the folder for the record, and what git needs to
    know about it. What is there already stays as it is.
    """
    directory.mkdir(parents=True, exist_ok=True)
    with stored_files(directory) as stored:
        created = stored.create()
    if claude:
        created += _offer_to_claude(directory)
    here = directory.resolve()
    for path in created:
        click.echo(f"Created {path.relative_to(here) if path.is_relative_to(here) else path}")
    if not created:
        click.echo("Everything is set up already")
        return
    if claude:
        click.echo(
            "Claude Code will ask to use the episteme server the next time it starts here"
        )
        if not shutil.which("uvx") and find_spec("mcp") is None:
            click.echo('The server is not installed yet: pip install "episteme-research[mcp]"')
        if directory / ".mcp.json" in created and Path(_mcp_command()).is_absolute():
            click.echo(
                "It starts the installation in this environment, by its full path. If you share "
                ".mcp.json, others need uv: install it, delete the file, and run this again"
            )
    click.echo("Next: write down a first hypothesis, in Python or through an agent. "
               "'episteme status' then says where things stand")


def _mcp_command() -> str:
    """Return how to start the MCP server from anywhere.

    An environment that is active here is not where Claude Code is started, so
    what is only found in it goes by its full path.
    """
    if shutil.which("uvx"):
        return "episteme-mcp"
    scripts = Path(sys.executable).parent
    elsewhere = os.pathsep.join(
        folder for folder in os.environ.get("PATH", "").split(os.pathsep)
        if folder and Path(folder).resolve() != scripts.resolve()
    )
    if shutil.which("episteme-mcp", path=elsewhere):
        return "episteme-mcp"
    return shutil.which("episteme-mcp", path=str(scripts)) or "episteme-mcp"


def _offer_to_claude(directory: Path) -> list[Path]:
    """Add the MCP server to the project's .mcp.json, for Claude Code.

    Through uvx where it is installed, so that the file works for everyone
    who clones the project, whatever storage the settings name by then. A
    server set up there already stays as it is.

    Returns:
        list[Path]: The file, if it was written.
    """
    path = directory / ".mcp.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except json.JSONDecodeError as exc:
        raise CannotRun(f"{path} is not valid JSON, so it was left as it is: {exc}") from exc
    servers = config.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise CannotRun(f"'mcpServers' in {path} is not a mapping, so it was left as it is")
    if "episteme" in servers:
        return []
    server = [_mcp_command(), "--agent-id", "claude"]
    if shutil.which("uvx"):
        server = ["uvx", "--from", "episteme-research[mcp,postgres]", *server]
    servers["episteme"] = {"command": server[0], "args": server[1:]}
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return [path]
