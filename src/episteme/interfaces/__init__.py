"""Interface adapters. Consumer entry points.

Interfaces:
  cli: the ``episteme`` command, for inspection, audits, and snapshots
  mcp: the ``episteme-mcp`` server, giving AI agents the gateway's verbs

Each interface is a thin adapter over ``client``, ``controlplane`` and
``views``. No business logic lives in any interface module, and each brings its
dependencies as an optional extra.

Add a new interface by creating a subdirectory here.
Nothing in ``controlplane``, ``views``, or ``epistemic`` needs to change.
"""
from __future__ import annotations


def install_hint(extra: str) -> str:
    """Return the command that installs an interface's dependencies.

    Args:
        extra: The optional extra, ``"cli"`` or ``"mcp"``.

    Returns:
        str: A complete ``pip install`` command.
    """
    return f'pip install "episteme-research[{extra}] @ git+https://github.com/cdowd010/episteme"'


__all__ = ["install_hint"]
