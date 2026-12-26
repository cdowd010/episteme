"""Named snapshots of a graph, one JSON file per label."""
from __future__ import annotations

from pathlib import Path
import re

from .json_repository import JsonRepository
from ..epistemic.ports import EpistemicGraphPort, GraphReader

_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class JsonSnapshotStore:
    """``SnapshotStore`` keeping each snapshot as a file in one directory.

    Snapshot files have the same format as the graph file.

    Args:
        directory: Where the snapshots are kept. Created on first save.
    """

    def __init__(self, directory: Path | str) -> None:
        self._directory = Path(directory)

    def save(self, label: str, graph: GraphReader, *, overwrite: bool = False) -> None:
        """Store a graph under a label.

        Args:
            label: Letters, digits, ``.``, ``_`` and ``-`` only.
            graph: The graph to store.
            overwrite: Whether to replace an existing snapshot.

        Raises:
            ValueError: If the label is not usable as a name.
            FileExistsError: If the label is taken and ``overwrite`` is not set.
        """
        path = self._path(label)
        if path.exists() and not overwrite:
            raise FileExistsError(f"Snapshot {label!r} already exists")
        JsonRepository(path).save(graph)

    def load(self, label: str) -> EpistemicGraphPort:
        """Return the graph stored under a label.

        Raises:
            ValueError: If the label is not usable as a name.
            FileNotFoundError: If there is no such snapshot.
        """
        path = self._path(label)
        if not path.exists():
            known = ", ".join(self.labels()) or "none yet"
            raise FileNotFoundError(f"No snapshot {label!r} (there are: {known})")
        return JsonRepository(path).load()

    def labels(self) -> list[str]:
        """Return the labels of all snapshots, oldest first."""
        files = sorted(self._directory.glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name))
        return [path.stem for path in files]

    def _path(self, label: str) -> Path:
        if not _LABEL.fullmatch(label):
            raise ValueError(
                f"{label!r} cannot be used as a snapshot label: use letters, digits, "
                f"'.', '_' and '-', starting with a letter or digit"
            )
        return self._directory / f"{label}.json"


__all__ = ["JsonSnapshotStore"]
