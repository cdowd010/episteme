"""Service protocols that act on an epistemic graph."""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Protocol

from ._ports_graph import EpistemicGraphPort
from .types import Finding


class GraphValidator(Protocol):
    """Validate an epistemic graph and return a structured finding list.

    Implementations may run domain invariant checks (``DomainValidator``)
    or deployment-specific structural checks. Multiple validators can be
    composed via ``validate_project``.
    """

    def validate(self, graph: EpistemicGraphPort) -> list[Finding]:
        """Run all validation rules and return findings.

        Args:
            graph: The epistemic graph to validate.

        Returns:
            list[Finding]: Zero or more findings describing integrity
                violations. An empty list means no issues were found.
        """
        ...


class ChangeValidator(GraphValidator, Protocol):
    """A validator that can check a change without checking everything again.

    The gateway uses ``validate_change`` on each write when its validator has
    it, and ``validate`` on the graphs before and after the write otherwise.
    Either way it learns the same: which findings the write introduced.
    """

    def validate_change(
        self, before: EpistemicGraphPort, after: EpistemicGraphPort
    ) -> tuple[list[Finding], list[Finding]]:
        """Return the findings a change may alter, as they were and as they are.

        Args:
            before: The graph before the change.
            after: The graph after it.

        Returns:
            tuple[list[Finding], list[Finding]]: Findings on the records the
                change may affect, before and after. Taken from what
                ``validate`` gives for each graph, the rest of its findings
                are the same in both.
        """
        ...


class ProseSync(Protocol):
    """Update managed-prose blocks derived from canonical epistemic state.

    Implementations know which prose blocks exist (e.g. generated
    markdown sections in the repository) and how to write them. The
    control-plane functions in ``prose.py`` depend on this protocol so
    that filesystem I/O stays out of the control plane.
    """

    def sync(
        self,
        graph: EpistemicGraphPort,
        *,
        dry_run: bool = False,
    ) -> dict[str, object]:
        """Update managed prose blocks to match canonical state.

        Args:
            graph: The epistemic graph to derive prose from.
            dry_run: When ``True``, compute changes but do not write
                anything to disk.

        Returns:
            dict[str, object]: A summary of which blocks were (or would
                be) updated, keyed by block name.
        """
        ...

    def verify(self, graph: EpistemicGraphPort) -> list[Finding]:
        """Report prose blocks that have drifted from canonical state.

        Args:
            graph: The epistemic graph to check against.

        Returns:
            list[Finding]: One finding per block whose on-disk content
                differs from what the graph would generate.
        """
        ...


class TransactionLog(Protocol):
    """Append-only provenance log for gateway mutations.

    Each successful gateway mutation records an entry so that external
    tools can watch, index, or react to state changes. The implementation
    decides the storage format (e.g. ``transaction_log.jsonl``).
    """

    def append(
        self,
        operation: str,
        identifier: str,
        resource_type: str,
        *,
        payload_hash: str | None = None,
        agent_id: str | None = None,
        transaction_id: str | None = None,
        timestamp: str | None = None,
        changes: Mapping[str, object] | None = None,
        reason: str | None = None,
    ) -> str:
        """Record a completed operation and return its transaction ID.

        Args:
            operation: Human-readable operation name, e.g.
                ``"register_hypothesis"``.
            identifier: The primary entity ID affected by the operation.
            resource_type: Canonical resource key (e.g. ``"hypothesis"``,
                ``"prediction"``) for easy log filtering without parsing
                the operation string.
            payload_hash: SHA-256 of the operation's payload, so that a
                claimed change can later be checked against the record.
            agent_id: Identity of the person or agent responsible.
            transaction_id: ID to use instead of generating one. For
                implementations that hand entries on to another log.
            timestamp: ISO 8601 time to use instead of now. As above.
            changes: Everything the operation changed, with the old and new
                values, in the form described in ``history.py``.
            reason: Why it was done, where that is asked for.

        Returns:
            str: A unique transaction ID for this log entry (e.g. a
                UUID or monotonic counter string).
        """
        ...

    def entries(self) -> Iterator[Mapping[str, object]]:
        """Return the entries recorded so far, oldest first."""
        ...

    def latest(
        self, identifier: str | None = None, agent_id: str | None = None
    ) -> Iterator[Mapping[str, object]]:
        """Return the entries recorded so far, latest first.

        Args:
            identifier: Leave out entries that do not mention this entity, if
                that saves going through them. Others may be among them.
            agent_id: The same for entries by someone else.
        """
        ...


class FileVersions(Protocol):
    """Tell versions of the project's files apart, such as the scripts of its analyses."""

    def version_of(self, path: str) -> str | None:
        """Return what identifies a file as it is now.

        Args:
            path: Where it is, from the project's folder.

        Returns:
            str | None: ``"sha256:..."``, which is another one once the file
                has changed. ``None`` if there is no such file in the project.
        """
        ...


class PayloadValidator(Protocol):
    """Validate inbound mutation payloads before the gateway mutates the graph.

    Implementations perform schema checks against the declared payload
    structure for each resource type. The gateway calls this before
    constructing domain entities, so type errors surface as structured
    ``Finding`` lists rather than Python exceptions.
    """

    def validate(
        self,
        resource: str,
        payload: Mapping[str, object],
        *,
        partial: bool = False,
    ) -> list[Finding]:
        """Return findings describing schema or structural issues, if any.

        Args:
            resource: Canonical resource key (e.g. ``"hypothesis"``,
                ``"prediction"``).
            payload: The inbound mutation payload to validate.
            partial: ``True`` when the payload holds only the fields being
                changed on an existing entity, so that absent required
                fields are not an error. Passed only when ``True``.

        Returns:
            list[Finding]: Zero or more schema or type findings. An
                empty list means the payload passed all checks.
        """
        ...


__all__ = [
    "ChangeValidator", "FileVersions", "GraphValidator", "PayloadValidator", "ProseSync",
    "TransactionLog",
]
