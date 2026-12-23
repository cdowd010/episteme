"""Command-line interface, for inspection, audits, and snapshots.

Needs the optional dependencies of the ``cli`` extra.
"""
from __future__ import annotations

from .. import install_hint


def main() -> None:
    """Run the ``episteme`` command."""
    try:
        from .app import cli
    except ModuleNotFoundError as exc:
        package = (exc.name or "").partition(".")[0]
        if package not in ("click", "rich"):
            raise
        raise SystemExit(
            f"The command line needs the {package!r} package. "
            f"Install it with: {install_hint('cli')}"
        ) from None
    cli()


__all__ = ["main"]
