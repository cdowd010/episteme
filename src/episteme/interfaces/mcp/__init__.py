"""MCP server, giving AI agents the same gateway that people use.

Needs the optional dependency of the ``mcp`` extra.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from .. import install_hint


def main() -> None:
    """Run the ``episteme-mcp`` command, serving over stdio."""
    parser = argparse.ArgumentParser(
        prog="episteme-mcp",
        description="Serve a research graph to an AI agent over MCP (stdio).",
    )
    parser.add_argument(
        "--workspace", "-w", type=Path,
        default=Path(os.environ.get("CLAUDE_PROJECT_DIR") or "."),
        help="folder holding the project (default: the project folder Claude Code names "
             "in CLAUDE_PROJECT_DIR, or else the current one)",
    )
    parser.add_argument(
        "--agent-id",
        help="name recorded on everything this agent writes; give each agent its own "
             "(required, unless --read-only)",
    )
    parser.add_argument(
        "--read-only", action="store_true",
        help="offer no tools that write, for agents that review the work of others",
    )
    args = parser.parse_args()
    if not args.workspace.is_dir():
        parser.error(f"--workspace: {args.workspace} is not a folder")
    if not args.read_only and not args.agent_id:
        parser.error("--agent-id is required, so that the record shows who wrote what")

    try:
        from .server import build_server
    except ModuleNotFoundError as exc:
        if (exc.name or "").partition(".")[0] != "mcp":
            raise
        raise SystemExit(
            "The MCP server needs version 2 or later of the 'mcp' package. "
            f"Install it with: {install_hint('mcp')}"
        ) from None
    build_server(args.workspace, agent_id=args.agent_id, read_only=args.read_only).run("stdio")


__all__ = ["main"]
