"""The files of a project, and keeping them in step with each other.

A project's data folder holds the graph as it is now (``graph.json``) and the
log of how it came about (``transactions.jsonl``). The log is complete, so each
says something about the other: this module notices when they disagree, and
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
    HashChainedTransactionLog,
    JsonRepository,
    JsonSnapshotStore,
    exclusive_lock,
)
from ..config import CONFIG_FILENAME, build_context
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
from ..epistemic.types import Finding, Severity

_CONFIG = """\
[episteme]
# Where the research record is kept, relative to this file.
project_dir = "project"

# Your own Markdown documents with tables that 'episteme prose' keeps up to date.
# prose = ["paper.md", "notes/*.md"]
"""

_GITIGNORE = """\
.cache/
data/.lock
data/*.tmp
"""

_GITATTRIBUTES = """\
# After merging a branch that changed these, run 'episteme merge'.
data/transactions.jsonl merge=union
data/graph.json -merge
"""

_SHOWN = 20
"""How many differences between the graph and the log to list one by one."""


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
        self.repo = JsonRepository(self._graph_file)
        self.log = HashChainedTransactionLog(self._log_file)
        self.snapshots = JsonSnapshotStore(self._data / "snapshots")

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

    def exclusive(self) -> AbstractContextManager[None]:
        """Keep other sessions from saving for the duration."""
        return exclusive_lock(self._graph_file)

    # ── Do the graph and the log agree? ───────────────────────────

    def check(self) -> list[Finding]:
        """Compare the stored graph with what the log adds up to.

        Returns:
            list[Finding]: CRITICAL findings for what differs, which means it
                was not changed through Episteme. None if the log is from
                before changes were logged in full, or cannot be followed
                (which its own ``verify`` reports).
        """
        if not self._data.is_dir():
            return []
        with self._undisturbed():
            entries = list(self.log.entries())
            stored = graph_state(self.repo.load())
        if not entries:
            return [Finding(
                Severity.WARNING, self._log_file.name,
                "There is no log of how this graph came about, so later changes to the "
                "file cannot be noticed. The next save starts one",
            )] if stored else []
        ends = list(read_history(entries).ends.values())
        if len(ends) != 1 or ends[0] is None:
            return []
        if not stored and ends[0]:
            return [Finding(
                Severity.CRITICAL, self._graph_file.name,
                f"The graph is missing or empty, but according to the log it has "
                f"{len(ends[0])} entities. 'episteme reconcile --keep log' brings them back",
            )]
        return self._differences(ends[0], stored)

    def _differences(self, logged: State, stored: State) -> list[Finding]:
        changes = state_changes(logged, stored)
        messages = []
        for key, change in changes.items():
            name = key.replace("/", " ", 1)
            if isinstance(change, dict):
                details = "; ".join(
                    f"{field} is {_brief(now)}, but {_brief(then)} in the log"
                    for field, (then, now) in change.items()
                )
                messages.append(f"{name}: {details}")
            elif change[0] is None:
                messages.append(f"{name} is not in the log")
            else:
                messages.append(f"{name} is in the log, but not in the graph")
        if len(messages) > _SHOWN:
            messages[_SHOWN:] = [f"{len(messages) - _SHOWN} more entities differ from the log"]
        advice = (
            ". It was changed outside Episteme, or a save was interrupted: accept or undo it "
            "with 'episteme reconcile'"
        )
        return [
            Finding(Severity.CRITICAL, self._graph_file.name, message + advice)
            for message in messages
        ]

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
            now = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}"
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

    def _undisturbed(self) -> AbstractContextManager[None]:
        """Keep other sessions from saving, where this one could save itself."""
        return self.exclusive() if os.access(self._data, os.W_OK) else nullcontext()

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


def _brief(value: object) -> str:
    """Show a value in a few words."""
    if value is None:
        return "empty"
    text = repr(value)
    return text if len(text) <= 60 else f"{text[:57]}..."


__all__ = ["HistoryError", "MergeReport", "Workspace"]
