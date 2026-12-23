"""JSON-file-backed graph repository.

Implements the ``GraphRepository`` protocol using a single JSON file on
the local filesystem. Serialization is a plain dict with one key per
entity collection; each collection is a list of serialized entity dicts.

The file format is::

    {
      "version": <int>,
      "hypotheses": [{...}, ...],
      "assumptions": [{...}, ...],
      ...
    }

Saving writes atomically via a temp-file rename so a crash mid-write
cannot leave a corrupt graph file, and holds a lock so that two processes
cannot write at once.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ._locking import exclusive_lock
from ..epistemic.codec import build_entity, entity_to_dict
from ..epistemic.errors import VersionConflictError
from ..epistemic.graph import EpistemicGraph
from ..epistemic.ports import EpistemicGraphPort

# Resource key and the collection it is stored under. Entities are written and
# read directly rather than through register_*, so the order is only cosmetic.
COLLECTIONS = {
    "parameter": "parameters",
    "assumption": "assumptions",
    "analysis": "analyses",
    "objective": "objectives",
    "hypothesis": "hypotheses",
    "prediction": "predictions",
    "dead_end": "dead_ends",
    "independence_group": "independence_groups",
    "pairwise_separation": "pairwise_separations",
    "discovery": "discoveries",
    "experiment": "experiments",
    "observation": "observations",
}


def graph_to_dict(graph: EpistemicGraphPort, version: int) -> dict[str, Any]:
    """Return the graph in the form in which it is stored.

    Args:
        graph: The graph to serialize.
        version: The version to record.

    Returns:
        dict[str, Any]: ``version``, and a list of entities per collection.
    """
    data: dict[str, Any] = {"version": version}
    for attr in COLLECTIONS.values():
        data[attr] = [entity_to_dict(entity) for entity in getattr(graph, attr).values()]
    return data


class JsonRepository:
    """``GraphRepository`` backed by a single JSON file.

    Attributes are persisted as a snapshot: every entity in every
    collection is serialized including backlink fields. Loading
    reconstructs the exact graph state by directly populating
    ``EpistemicGraph`` fields rather than replaying ``register_*``
    calls, so topological order is irrelevant and backlinks are
    restored without duplication.

    Args:
        path: Path to the JSON file. The file and any parent directories
            are created on the first ``save`` call. If the file does not
            exist when ``load`` is called an empty ``EpistemicGraph`` is
            returned.
    """

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)

    @property
    def supports_native_validation(self) -> bool:
        return False

    # ── GraphRepository protocol ───────────────────────────────────

    def load(self) -> EpistemicGraph:
        """Deserialize and return the full epistemic graph from the JSON file.

        Returns:
            EpistemicGraph: The fully hydrated graph. Returns an empty
                graph (version 0, no entities) if the file does not exist.

        Raises:
            ValueError: If the file is not valid JSON, or holds something
                that is not a graph this version of Episteme can read. The
                message names the file and the entity.
        """
        if not self._path.exists():
            return EpistemicGraph()

        try:
            raw: dict[str, Any] = json.loads(self._path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{self._path} is not valid JSON: {exc}") from exc

        # Entities are placed directly rather than through register_* so that
        # topological ordering is not required and backlinks are restored
        # exactly as saved. check_refs is what verifies a hand-edited file.
        collections: dict[str, dict[str, Any]] = {}
        for resource, attr in COLLECTIONS.items():
            entities = collections[attr] = {}
            for entry in raw.get(attr, []):
                try:
                    entity = build_entity(resource, entry)
                except (TypeError, ValueError, AttributeError) as exc:
                    name = entry.get("id") if isinstance(entry, dict) else entry
                    raise ValueError(f"{self._path}: cannot read {resource} {name!r}: {exc}") from exc
                if entity.id in entities:
                    raise ValueError(f"{self._path}: {resource} {entity.id!r} appears twice")
                entities[entity.id] = entity

        return EpistemicGraph(version=int(raw.get("version", 0)), **collections)

    def save(self, graph: EpistemicGraphPort) -> None:
        """Serialize and atomically write the graph to the JSON file.

        The file is written to a sibling ``.tmp`` file first, then
        renamed over the target. This ensures a crash mid-write cannot
        leave a partial or corrupt file.

        Args:
            graph: The graph to persist. Any object conforming to
                ``EpistemicGraphPort`` is accepted.

        Raises:
            OSError: If the file cannot be written (permissions, disk full, …).
        """
        with exclusive_lock(self._path):
            self._write(graph, graph.version)

    def save_if_version(
        self, graph: EpistemicGraphPort, expected_version: int
    ) -> EpistemicGraphPort:
        """Write the graph only if nobody else has saved since it was loaded.

        Checking and writing happen under one lock, so two sessions cannot
        both succeed.

        Args:
            graph: The graph to persist.
            expected_version: The version the graph was loaded at. A file
                that does not exist yet has version 0.

        Returns:
            EpistemicGraphPort: The graph as stored, with its new version.

        Raises:
            VersionConflictError: If the stored version is a different one.
            OSError: If the file cannot be written.
        """
        with exclusive_lock(self._path):
            actual = self._stored_version()
            if actual != expected_version:
                raise VersionConflictError(expected_version, actual)
            self._write(graph, actual + 1)
        return EpistemicGraph(
            version=actual + 1,
            **{attr: getattr(graph, attr) for attr in COLLECTIONS.values()},
        )

    def _stored_version(self) -> int:
        if not self._path.exists():
            return 0
        return int(json.loads(self._path.read_text(encoding="utf-8")).get("version", 0))

    def _write(self, graph: EpistemicGraphPort, version: int) -> None:
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(graph_to_dict(graph, version), indent=2), encoding="utf-8")
        os.replace(tmp, self._path)
