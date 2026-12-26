"""What is stored for a project, and keeping it in order.

That is the graph as it is now and the log of how it came about: in files
(``graph.json`` and ``transactions.jsonl`` in the project's data folder), or in
the database that the settings name. The log is complete, so each says
something about the other. This module settles it when they disagree, and
combines two versions of a project after a git merge.
"""
from __future__ import annotations

from collections.abc import Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from typing import Literal

from ..adapters import (
    CONFLICT_MARKER,
    FILES,
    JsonSnapshotStore,
    ProjectFiles,
    exclusive_lock,
    left_in,
    open_storage,
)
from ..config import CONFIG_FILENAME, build_context, filled_in, write_storage
from ..controlplane.merge import MergeConflict, Side, merge_states
from ..epistemic.history import (
    GENESIS,
    State,
    build_graph,
    common_ancestor,
    graph_state,
    read_history,
    state_changes,
)
from ..epistemic.ports import EpistemicGraphPort, GraphReader
from ..epistemic.types import Finding, Severity

_CONFIG = """\
[episteme]
# Where the research record is kept, relative to this file.
project_dir = "project"

# How it is kept there: in JSON files, which suit git, or in a database, which
# suits large records, and many people or agents at once. Do not change this by
# hand. These take the record along, and then change it:
#   episteme move sqlite
#   episteme move 'postgresql://user:${EPISTEME_PASSWORD}@host/database'
storage = "files"

# Your own Markdown documents with tables that 'episteme prose' keeps up to date.
# prose = ["paper.md", "notes/*.md"]
"""

_GITIGNORE = """\
.cache/
data/.lock
data/*.tmp
data/*.db-shm
data/*.db-wal
"""

_GITATTRIBUTES = """\
# After merging a branch that changed these, run 'episteme merge'.
data/transactions.jsonl merge=union
data/graph.json -merge
"""


class HistoryError(ValueError):
    """The log cannot be used for what was asked."""


@dataclass
class MergeReport:
    """What came of combining separate histories.

    Attributes:
        merged: Whether the result was written.
        conflicts: Fields that need a decision, if it was not.
        renamed: New ID by ``"<resource>/<old id>"``.
        kept: Entities that one side removed and the other still needs.
    """

    merged: bool
    conflicts: list[MergeConflict] = field(default_factory=list)
    renamed: dict[str, str] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)


class Workspace:
    """The stored data of one project.

    Args:
        root: The workspace folder.
    """

    def __init__(self, root: Path | str = ".") -> None:
        self._context = build_context(Path(root))
        self._data = self._context.paths.data_dir
        self._graph_file = self._data / "graph.json"
        self._log_file = self._data / "transactions.jsonl"
        self.repo = open_storage(self._context.config.storage, self._context.workspace, self._data)
        self.log = self.repo.log
        self.snapshots = JsonSnapshotStore(self._data / "snapshots")
        self.files = ProjectFiles(self._context.workspace)

    def create(self) -> list[Path]:
        """Set up the folder for a project. Leaves alone what is there already.

        Returns:
            list[Path]: The files that were created.
        """
        project = self._context.paths.project_dir
        self._data.mkdir(parents=True, exist_ok=True)
        created = []
        for path, text in (
            (self._context.workspace / CONFIG_FILENAME, _CONFIG),
            (project / ".gitignore", _GITIGNORE),
            (project / ".gitattributes", _GITATTRIBUTES),
        ):
            if not path.exists():
                path.write_text(text, encoding="utf-8")
                created.append(path)
        return created

    def load(self) -> EpistemicGraphPort:
        """Return the graph as it is stored now.

        Raises:
            ValueError: If there is none yet where the settings say, but there
                is one that they no longer lead to.
        """
        graph = self.repo.load()
        self._require_in_place(graph)
        return graph

    def _require_in_place(self, graph: GraphReader) -> None:
        """Refuse to take a record for empty because the setting was changed by hand."""
        left = left_in(self._data) if graph.version == 0 else None
        if left is not None:
            raise ValueError(
                f"There is a record in {self._data}, but the storage setting in "
                f"{CONFIG_FILENAME} leads elsewhere, where there is none. If it was changed by "
                f"hand, set it back to {left!r}, and use 'episteme move' to take the record along"
            )

    @property
    def in_files(self) -> bool:
        """Whether the record is kept in files here, rather than in a database."""
        return self._context.config.storage == FILES

    def move_to(self, setting: str) -> None:
        """Move the record to another storage, its log included.

        The settings then name the new one. What is in the old one stays there.

        Args:
            setting: The ``storage`` setting for it, as in ``episteme.toml``.

        Raises:
            HistoryError: If the record and its log do not agree.
            ValueError: If there is no such storage, there is a record there, or
                the settings do not lead to the one there is here.
        """
        broken = [f for f in self.check() if f.severity == Severity.CRITICAL]
        if broken:
            raise HistoryError(
                f"Put this right before moving: {broken[0].source}: {broken[0].message}"
            )
        target = open_storage(filled_in(setting), self._context.workspace, self._data)
        with self.exclusive():
            graph, lines = self.repo.contents()
            self._require_in_place(graph)
            target.fill(graph, lines)
            write_storage(self._context.workspace, setting)

    def exclusive(self) -> AbstractContextManager[None]:
        """Keep other sessions from saving files here for the duration."""
        return exclusive_lock(self._graph_file) if self.in_files else nullcontext()

    def check(self) -> list[Finding]:
        """Report whether the log was altered, or does not lead to the graph."""
        return self.repo.check()

    # ── Making them agree ─────────────────────────────────────────

    def reconcile(
        self, keep: Literal["graph", "log"], *, reason: str = "", agent_id: str | None = None
    ) -> list[str]:
        """Settle a disagreement between the graph and the log.

        Args:
            keep: ``"graph"`` accepts the graph as it is, and adds the changes
                to the log. ``"log"`` undoes them, keeping the graph as it was
                as a snapshot.
            reason: Why the changes are right. Required to accept them.
            agent_id: Who decided.

        Returns:
            list[str]: The entities concerned. Empty if there was nothing to do.

        Raises:
            HistoryError: If the log cannot be followed, or there is no reason.
        """
        if not self.in_files:
            return self._reconcile_database(keep, reason, agent_id)
        with self.exclusive():
            logged = self._logged_state()
            try:
                stored = self.repo.load()
            except ValueError:
                if keep == "graph":
                    raise
                stored = None
            changes = {} if stored is None else state_changes(logged, graph_state(stored))
            if stored is not None and not changes:
                return []
            if keep == "graph":
                if not reason.strip():
                    raise HistoryError("Say why the changes are right")
                self.log.append(
                    "edit_outside", "graph", "graph",
                    changes=changes, reason=reason, agent_id=agent_id,
                )
                return list(changes)
            now = _moment()
            if stored is None:
                os.replace(self._graph_file, self._data / f"graph-unreadable-{now}.json")
                version = 0
            else:
                self.snapshots.save(f"before-reconcile-{now}", stored)
                version = stored.version
            self.repo.save(build_graph(logged, version + 1))
            return list(changes) or list(logged)

    def merge(self, *, prefer: Side | None = None, agent_id: str | None = None) -> MergeReport:
        """Combine histories that went separate ways, as after a git merge.

        Works from the log, which may still have git's conflict markers in it.
        The graph file is written anew, whatever git made of it.

        Args:
            prefer: Which side to follow where both changed the same field.
                Without it, nothing is written if there is such a field.
            agent_id: Who is merging.

        Returns:
            MergeReport: What was combined, or what needs a decision.

        Raises:
            HistoryError: If there is nothing to combine, or the log has been
                altered or does not go back far enough.
        """
        if not self.in_files:
            raise HistoryError("A record in a database has one history: there is nothing to merge")
        with self.exclusive():
            self._remove_conflict_markers()
            broken = [f for f in self.log.verify() if ":" in f.source]
            if broken:
                raise HistoryError(f"{broken[0].source}: {broken[0].message}")
            report = MergeReport(True)
            history = read_history(self.log.entries())
            if len(history.ends) < 2:
                raise HistoryError("There is only one history here, so there is nothing to merge")
            (main, state), *others = history.ends.items()
            joints = []
            for other, their_state in others:
                fork = common_ancestor(history, main, other)
                base = {} if fork == GENESIS else history.forks.get(fork)
                if state is None or their_state is None or base is None:
                    raise HistoryError(
                        "The log does not say what the graph was when the two sides parted, "
                        "because that is from before changes were logged in full"
                    )
                outcome = merge_states(base, state, their_state, prefer=prefer)
                if outcome.conflicts and prefer is None:
                    return MergeReport(False, outcome.conflicts)
                joints.append((other, state_changes(state, outcome.state)))
                state = outcome.state
                report.renamed.update(outcome.renamed)
                report.kept.extend(outcome.kept)
            for other, changes in joints:
                main = self.log.join(main, other, changes=changes, agent_id=agent_id)
            self.repo.save(build_graph(state, self._highest_version() + 1))
            return report

    # ── Private helpers ───────────────────────────────────────────

    def _reconcile_database(
        self, keep: Literal["graph", "log"], reason: str, agent_id: str | None
    ) -> list[str]:
        with self.repo.transaction() as transaction:
            logged, stored = self._logged_state(), transaction.graph
            changes = state_changes(logged, graph_state(stored))
            if not changes:
                return []
            if keep == "log":
                self.snapshots.save(f"before-reconcile-{_moment()}", stored)
                transaction.write(build_graph(logged))
            elif reason.strip():
                transaction.write(stored, [{
                    "operation": "edit_outside", "identifier": "graph", "resource_type": "graph",
                    "changes": changes, "reason": reason, "agent_id": agent_id,
                }])
            else:
                raise HistoryError("Say why the changes are right")
        return list(changes)

    def _logged_state(self) -> State:
        broken = self.log.verify()
        if broken:
            raise HistoryError(f"{broken[0].source}: {broken[0].message}")
        ends = list(read_history(self.log.entries()).ends.values())
        if len(ends) != 1 or ends[0] is None:
            raise HistoryError("The log does not say what the graph should be")
        return ends[0]

    def _remove_conflict_markers(self) -> None:
        """Keep the entries of both sides, each once."""
        if not self._log_file.exists():
            return
        lines = self._log_file.read_text(encoding="utf-8").splitlines()
        kept = list(dict.fromkeys(line for line in lines if not CONFLICT_MARKER.match(line)))
        if kept != lines:
            temporary = self._log_file.with_suffix(".tmp")
            temporary.write_text("".join(f"{line}\n" for line in kept), encoding="utf-8")
            os.replace(temporary, self._log_file)

    def _highest_version(self) -> int:
        """Read the version from a file that may not be valid JSON."""
        if not self._graph_file.exists():
            return 0
        text = self._graph_file.read_text(encoding="utf-8")
        found: Iterable[str] = re.findall(r'^\W*"version": (\d+)', text, re.M)
        return max(map(int, found), default=0)


def _moment() -> str:
    """Return the time, for use in a name."""
    return f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}"


__all__ = ["HistoryError", "MergeReport", "Workspace"]
