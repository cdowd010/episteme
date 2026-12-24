"""Protocols for keeping a graph, the log of its changes, and snapshots of it."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from typing import Protocol

from ._ports_graph import EpistemicGraphPort
from ._ports_services import TransactionLog
from .types import Finding


class RepositoryTransaction(Protocol):
    """One save: what is stored now, and what is to be stored instead."""

    @property
    def graph(self) -> EpistemicGraphPort:
        """The graph as it is stored: before the transaction ends, what it
        starts from, and afterwards, what it wrote."""
        ...

    def write(
        self, graph: EpistemicGraphPort, entries: Iterable[Mapping[str, object]] = ()
    ) -> None:
        """Say what to store when the transaction ends.

        Args:
            graph: The graph to store, made from ``graph`` by changing it. What
                has not changed need not be written again.
            entries: Entries for the log that say how it came about, as the
                arguments of ``TransactionLog.append``.
        """
        ...


class GraphRepository(Protocol):
    """Where a graph is kept, and the log of how it came about.

    ``EpistemeClient`` depends on this protocol rather than on any way of
    storing things. An implementation may keep the graph in memory, or fetch
    records as they are asked for (see ``_layers.StoredCollection``).
    """

    @property
    def log(self) -> TransactionLog | None:
        """The log that ``transaction`` adds to, or ``None`` if none is kept."""
        ...

    def load(self) -> EpistemicGraphPort:
        """Return the graph as it is stored now."""
        ...

    def save(self, graph: EpistemicGraphPort) -> None:
        """Store a graph, whatever is there now, and log nothing.

        For putting a graph there in the first place, or back in order.
        Changes to one go through ``transaction``.

        Args:
            graph: The graph to store.
        """
        ...

    def transaction(
        self, since: EpistemicGraphPort | None = None
    ) -> AbstractContextManager[RepositoryTransaction]:
        """Change what is stored, in one step that nothing comes between.

        What is written takes effect when the context ends, the graph and the
        log entries together. If an exception ends it, nothing does. No other
        session's change can take effect in between and go unnoticed, if it
        touches anything this transaction read.

        Args:
            since: The graph this session has been working from. The
                transaction's ``graph`` is this very object if it is certain
                that storage still holds it, and a newer one otherwise.

        Returns:
            AbstractContextManager[RepositoryTransaction]: The transaction.

        Raises:
            TransactionConflictError: When it ends, if another session got in
                its way. Nothing was written, and it can be tried again.
        """
        ...

    def contents(self) -> tuple[EpistemicGraphPort, Iterable[str]]:
        """Return the graph and the lines of its log, as of the same moment."""
        ...

    def fill(self, graph: EpistemicGraphPort, lines: Iterable[str]) -> None:
        """Take over the ``contents`` of another repository, as they are.

        Args:
            graph: The graph.
            lines: The lines of its log.

        Raises:
            ValueError: If there is something here already.
        """
        ...

    def check(self) -> list[Finding]:
        """Report what is wrong with what is stored, apart from its content.

        Returns:
            list[Finding]: If the log was altered, or does not lead to the
                stored graph, which then was changed in some other way.
        """
        ...


class SnapshotStore(Protocol):
    """Storage for named copies of a graph, separate from the live one."""

    def save(self, label: str, graph: EpistemicGraphPort, *, overwrite: bool = False) -> None:
        """Store a graph under a label.

        Raises:
            FileExistsError: If the label is taken and ``overwrite`` is not set.
        """
        ...

    def load(self, label: str) -> EpistemicGraphPort:
        """Return the graph stored under a label.

        Raises:
            FileNotFoundError: If there is no such snapshot.
        """
        ...

    def labels(self) -> list[str]:
        """Return the labels of all snapshots, oldest first."""
        ...


__all__ = ["GraphRepository", "RepositoryTransaction", "SnapshotStore"]
