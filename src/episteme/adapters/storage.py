"""Opening the storage that a project's settings name.

The ``storage`` setting in ``episteme.toml`` is one of:

- ``"files"``, or nothing: JSON files in the project's data folder.
- ``"sqlite"``: a SQLite file there. ``"sqlite:PATH"`` puts it elsewhere.
- ``"postgresql://..."``: a PostgreSQL database.
- ``"NAME:..."``: whatever a package offers under that name, as an entry point
  in the group ``episteme.storage``. It is called with the setting and the
  workspace folder, and returns a ``GraphRepository``.
"""
from __future__ import annotations

from importlib.metadata import entry_points
from pathlib import Path

from .json_repository import JsonRepository
from .transaction_log import HashChainedTransactionLog
from ..epistemic.ports import GraphRepository

FILES = "files"
GROUP = "episteme.storage"

_GRAPH = "graph.json"
_DATABASE = "episteme.db"


def open_storage(setting: str, workspace: Path, data: Path) -> GraphRepository:
    """Open the storage that a setting names.

    Args:
        setting: The ``storage`` setting.
        workspace: The workspace folder, which paths are relative to.
        data: The project's data folder.

    Returns:
        GraphRepository: Where the graph and its log are kept.

    Raises:
        ValueError: If nothing goes by that name.
        OSError: If it cannot be opened.
    """
    name, _, rest = setting.partition(":")
    if setting == FILES:
        return JsonRepository(
            data / _GRAPH, HashChainedTransactionLog(data / "transactions.jsonl")
        )
    if name == "sqlite":
        from .sqlite import SqliteRepository

        path = rest.removeprefix("///")
        return SqliteRepository(workspace / path if path else data / _DATABASE)
    if name in ("postgresql", "postgres"):
        try:
            from .postgres import PostgresRepository
        except ImportError as exc:
            raise ValueError(
                "storage: PostgreSQL needs psycopg: pip install 'episteme-research[postgres]' "
                f"({exc})"
            ) from exc
        return PostgresRepository(setting)
    offered = {entry.name: entry for entry in entry_points(group=GROUP)}
    if name in offered:
        return offered[name].load()(setting, workspace)
    known = ", ".join([FILES, "sqlite", "postgresql", *sorted(offered)])
    raise ValueError(f"storage: nothing goes by the name {name!r} (there is {known})")


def left_in(data: Path) -> str | None:
    """Return the ``storage`` setting of a record in a project's data folder.

    Args:
        data: The project's data folder.

    Returns:
        str | None: ``None`` if nothing was ever saved there.
    """
    for setting, name in ((FILES, _GRAPH), ("sqlite", _DATABASE)):
        if (data / name).exists() and open_storage(setting, data, data).load().version > 0:
            return setting
    return None


__all__ = ["FILES", "GROUP", "left_in", "open_storage"]
