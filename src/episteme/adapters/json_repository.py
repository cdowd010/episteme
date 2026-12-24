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
cannot write at once. The whole file is read and written each time, which
suits a project of up to some thousands of entries.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
import json
import os
from pathlib import Path
import re
from typing import Any

from ._agreement import baseline, disagreements
from ._locking import exclusive_lock
from .transaction_log import HashChainedTransactionLog
from ..epistemic.codec import COLLECTIONS, build_entity, entity_to_dict
from ..epistemic.graph import EpistemicGraph
from ..epistemic.history import graph_state
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import Finding

_VERSION = re.compile(rb'\s*\{\s*"version":\s*(\d+)\s*[,}]')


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
        log: The log that each transaction adds to, kept in the same folder.
    """

    def __init__(self, path: Path | str, log: HashChainedTransactionLog | None = None) -> None:
        self._path = Path(path)
        self._log = log

    @property
    def log(self) -> HashChainedTransactionLog | None:
        """The log that each transaction adds to."""
        return self._log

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

        text = self._path.read_text(encoding="utf-8")
        try:
            raw: dict[str, Any] = json.loads(text)
        except json.JSONDecodeError as exc:
            if re.search(r"^<{7} ", text, re.M):
                raise ValueError(
                    f"{self._path} has conflicts from a git merge: run 'episteme merge'"
                ) from exc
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
                    raise ValueError(
                        f"{self._path}: {resource} {entity.id!r} appears twice. "
                        f"If this is from a git merge, run 'episteme merge'"
                    )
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
            os.replace(self._prepare(graph, graph.version), self._path)

    @contextmanager
    def transaction(self, since: EpistemicGraphPort | None = None) -> Iterator[_Transaction]:
        """Hold the lock, and write the graph and the log entries at the end.

        Sessions take turns, so none ever gets in the way of another.

        Args:
            since: The graph this session has been working from. It is taken
                to be what is stored if the versions are the same, which saves
                reading the file.

        Yields:
            _Transaction: The stored graph, and where to put its successor.

        Raises:
            OSError: If the files cannot be written. They are as they were.
            ValueError: If the graph cannot be read, or git left a conflict in
                the log.
        """
        with exclusive_lock(self._path):
            if self._log is not None:
                self._log.require_no_conflicts()
            current = since
            if since is None or since.version != self._stored_version():
                current = self.load()
            transaction = _Transaction(current)
            yield transaction
            if transaction.written is not None:
                transaction.graph = self._commit(current, *transaction.written)

    def contents(self) -> tuple[EpistemicGraph, list[str]]:
        """Return the graph and the lines of its log, as of the same moment."""
        with exclusive_lock(self._path):
            return self.load(), list(self._log.lines()) if self._log is not None else []

    def fill(self, graph: EpistemicGraphPort, lines: Iterable[str]) -> None:
        """Take over the ``contents`` of another repository, as they are.

        Raises:
            ValueError: If there are files here already.
        """
        with exclusive_lock(self._path):
            if self._path.exists() or (self._log is not None and any(self._log.lines())):
                raise ValueError(f"There is a record in {self._path.parent} already")
            temporary = self._prepare(graph, graph.version)
            with self._log.all_or_nothing() if self._log is not None else nullcontext():
                if self._log is not None:
                    self._log.write_lines(lines)
                os.replace(temporary, self._path)

    def check(self) -> list[Finding]:
        """Report whether the log was altered, or does not lead to the graph.

        Returns:
            list[Finding]: What is wrong. Nothing if no log is kept.
        """
        if self._log is None or not self._path.parent.is_dir():
            return []
        with self._undisturbed():
            entries = list(self._log.entries())
            stored = graph_state(self.load())
            findings = self._log.verify()
        return findings + disagreements(
            entries, stored, graph_name=self._path.name, log_name=self._log.name,
            advice="It was changed outside Episteme, or a save was interrupted: accept or undo it "
            "with 'episteme reconcile'",
        )

    # ── Private helpers ────────────────────────────────────────────

    def _commit(
        self, before: EpistemicGraphPort, graph: EpistemicGraphPort,
        entries: Iterable[Mapping[str, object]],
    ) -> EpistemicGraph:
        """Write the graph and the log, or neither.

        The new graph is on disk, though not yet in place, before the log
        says so. A crash in between leaves the log one step ahead, which
        ``check`` reports, and nothing is lost.
        """
        version = before.version + 1
        temporary = self._prepare(graph, version)
        with self._log.all_or_nothing() if self._log is not None else nullcontext():
            if self._log is not None:
                for entry in self._accounting_for(before, list(entries)):
                    self._log.append(**entry)
            os.replace(temporary, self._path)
        return EpistemicGraph(
            version=version, **{attr: getattr(graph, attr) for attr in COLLECTIONS.values()}
        )

    def _accounting_for(
        self, before: EpistemicGraphPort, entries: list[Mapping[str, object]]
    ) -> Iterator[Mapping[str, object]]:
        """Yield the entries, after one with the whole graph if the log lacks it.

        It does if it was started later than the graph, or is from an older
        version.
        """
        last = self._log.last_entry()
        lacking = "changes" not in last if last else any(
            getattr(before, attr) for attr in COLLECTIONS.values()
        )
        if entries and lacking:
            yield baseline(before, entries[0])
        yield from entries

    def _undisturbed(self) -> AbstractContextManager[None]:
        """Keep other sessions from saving, where this one could save itself."""
        folder = self._path.parent
        return exclusive_lock(self._path) if os.access(folder, os.W_OK) else nullcontext()

    def _stored_version(self) -> int:
        """Return the stored graph's version, reading no more than it takes."""
        if not self._path.exists():
            return 0
        with self._path.open("rb") as fh:
            start = _VERSION.match(fh.read(100))
        if start:
            return int(start[1])
        return int(json.loads(self._path.read_text(encoding="utf-8")).get("version", 0))

    def _prepare(self, graph: EpistemicGraphPort, version: int) -> Path:
        """Write a graph next to the file, ready to take its place."""
        temporary = self._path.with_suffix(".tmp")
        text = json.dumps(graph_to_dict(graph, version), indent=2)
        temporary.write_text(text, encoding="utf-8")
        return temporary


class _Transaction:
    """What one transaction starts from, and what it is to write."""

    def __init__(self, graph: EpistemicGraphPort) -> None:
        self.graph = graph
        self.written: tuple[EpistemicGraphPort, Iterable[Mapping[str, object]]] | None = None

    def write(
        self, graph: EpistemicGraphPort, entries: Iterable[Mapping[str, object]] = ()
    ) -> None:
        self.written = (graph, entries)
