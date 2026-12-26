"""The ``episteme`` command and its subcommands.

Commands look at the research record, and look after the files it is kept in.
Recording research is done through the Python API or the MCP server. The one
exception is accepting a finding, which only a person may do.

Exit codes: 0 when all is well, 1 when there are CRITICAL findings (or, for
``prose --check``, blocks out of date), 2 when the command could not do its work.
"""
from __future__ import annotations

import click

from ... import __version__
from .documents import export, prose, render
from .looking import health, list_, log_, search, show, status, validate
from .reviewing import accept, reopen, review
from .setting_up import init
from .storing import merge, move, reconcile, snapshot


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="episteme")
def cli() -> None:
    """Inspect and audit a research graph, and write documents from it.

    Exit codes: 0 when all is well, 1 when there are CRITICAL findings or
    'prose --check' finds a block out of date, 2 when the command could not run.
    """


for command in (
    init,
    health, validate, status, list_, search, show, log_,
    review, accept, reopen,
    merge, reconcile, move, snapshot,
    render, export, prose,
):
    cli.add_command(command)


__all__ = ["cli"]
