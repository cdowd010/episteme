"""Exports of the whole graph for use in other tools, and where to put them."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
import csv
from dataclasses import fields
import io
import json
from pathlib import Path

from .json_repository import COLLECTIONS, graph_to_dict
from ..epistemic.codec import get_entity_class, serialize_value
from ..epistemic.ports import Artifact, EpistemicGraphPort


class JsonExporter:
    """``GraphExporter`` producing one JSON file, in the format the graph is stored in."""

    def export(self, graph: EpistemicGraphPort) -> Iterator[Artifact]:
        """Yield the graph as one artifact, ``graph.json``.

        Args:
            graph: The epistemic graph to export.

        Yields:
            Artifact: The whole graph.
        """
        yield Artifact("graph.json", graph_to_dict(graph, graph.version), "application/json")


class CsvExporter:
    """``GraphExporter`` producing one CSV table per kind of entity.

    For spreadsheets and data frames. Every table has a header row, also when
    there is nothing in it. Sets of IDs and tags are separated by ``"; "``,
    structured values are written as JSON, and an absent value is empty.
    """

    def export(self, graph: EpistemicGraphPort) -> Iterator[Artifact]:
        """Yield one table per entity type, e.g. ``predictions.csv``.

        Args:
            graph: The epistemic graph to export.

        Yields:
            Artifact: One table.
        """
        for resource, collection in COLLECTIONS.items():
            names = [f.name for f in fields(get_entity_class(resource))]
            buffer = io.StringIO()
            writer = csv.writer(buffer, lineterminator="\n")
            writer.writerow(names)
            for _, entity in sorted(getattr(graph, collection).items()):
                writer.writerow([_cell(getattr(entity, name)) for name in names])
            yield Artifact(f"{collection}.csv", buffer.getvalue(), "text/csv")


class DirectorySink:
    """``ArtifactSink`` that writes each artifact to a file.

    Args:
        directory: Where the files go. Created if needed. Files of the same
            name are replaced.
    """

    def __init__(self, directory: Path | str) -> None:
        self._directory = Path(directory)
        self.written: list[Path] = []
        """The files written so far, in order."""

    def emit(self, artifacts: Iterable[Artifact]) -> None:
        """Write the artifacts, each as soon as it is produced.

        Args:
            artifacts: The artifacts to write. Their names are file names.

        Raises:
            ValueError: If a name is not a plain file name.
            OSError: If a file cannot be written.
        """
        self._directory.mkdir(parents=True, exist_ok=True)
        for artifact in artifacts:
            if Path(artifact.name).name != artifact.name:
                raise ValueError(f"{artifact.name!r} is not a plain file name")
            path = self._directory / artifact.name
            path.write_bytes(artifact.to_bytes())
            self.written.append(path)


def _cell(value: object) -> object:
    if isinstance(value, (set, frozenset)):
        return "; ".join(serialize_value(value))
    value = serialize_value(value)
    if value is None or isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return value
    return json.dumps(value, ensure_ascii=False)


__all__ = ["CsvExporter", "DirectorySink", "JsonExporter"]
