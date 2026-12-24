"""Client-facing result and error types.

These types define the public client contract independently from the
client orchestration and resource helper surfaces.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Generic, TypeVar

from ..epistemic.types import Finding


ResultData = TypeVar("ResultData")


def listed(values: object) -> object:
    """Turn any iterable of IDs or labels into a list, for the payload.

    A lone string is passed through, and the gateway reads it as a list of
    one. Splitting ``"A-001"`` into characters would only produce a baffling
    error.
    """
    return values if values is None or isinstance(values, str) else list(values)


@dataclass(frozen=True)
class ClientResult(Generic[ResultData]):
    """Typed wrapper over a gateway result returned by every client operation.

    An operation that fails raises ``EpistemeClientError`` instead, unless
    the client was made with ``connect(raise_on_error=False)``. Then check
    ``status`` before reading ``data``.

    Attributes:
        status: Outcome of the operation. Mirrors ``GatewayResult.status``.
            Common values: ``"ok"`` (success), ``"BLOCKED"`` (domain
            invariant blocked the write), ``"error"`` (bad input).
        changed: ``True`` when the in-memory graph was modified. Always
            ``False`` for ``dry_run=True`` calls and read operations.
        message: Human-readable summary of the outcome.
        findings: What the operation gave rise to (schema violations,
            invariant failures, coverage warnings). Findings that were
            already true beforehand are left to ``client.validate()``.
        transaction_id: Opaque string from the transaction log for
            successful mutations, or ``None``.
        data: The typed operation output: a domain entity for ``get``
            and mutation operations; a list for ``list`` and ``apply``; a
            dict for ``query``. ``None`` for error results.
    """

    status: str
    changed: bool
    message: str
    findings: list[Finding] = field(default_factory=list)
    transaction_id: str | None = None
    data: ResultData | None = None


class EpistemeClientError(Exception):
    """Raised when the gateway returns a non-success status.

    Not raised with ``connect(raise_on_error=False)``. The ``status``,
    ``message``, and ``findings`` fields carry the same information that
    would then appear in a ``ClientResult``.

    Attributes:
        status: The gateway status string that triggered the error
            (e.g. ``"BLOCKED"`` or ``"error"``).
        message: Human-readable error description.
        findings: Structured findings associated with the error, if any.
    """

    def __init__(
        self,
        status: str,
        message: str,
        findings: list[Finding] | None = None,
    ) -> None:
        """Initialize a client error.

        Args:
            status: The gateway status that triggered this error.
            message: Human-readable description of the failure.
            findings: Optional structured findings from the gateway
                (schema violations, invariant failures, etc.).
        """
        super().__init__(message)
        self.status = status
        self.message = message
        self.findings = findings or []


class SaveConflictError(EpistemeClientError):
    """Raised by ``save()`` when another session changed the same things.

    Nothing was written, and this session's changes are still in memory.
    Call ``client.refresh()`` to start again from the stored graph.

    Attributes:
        name_taken: Whether that is all there is to it: something was
            registered without an ``id``, and someone else was given the same
            one at the same time. Doing the same again gives it another.
    """

    def __init__(
        self, message: str, findings: list[Finding] | None = None, *, name_taken: bool = False
    ) -> None:
        super().__init__("conflict", message, findings)
        self.name_taken = name_taken


__all__ = ["ClientResult", "EpistemeClientError", "SaveConflictError"]
