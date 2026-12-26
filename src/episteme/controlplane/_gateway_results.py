"""Gateway result types."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..epistemic.types import Finding


@dataclass(frozen=True)
class Mutation:
    """One change to the graph, described as data.

    What ``Gateway.apply`` takes a list of, and what the gateway keeps for
    each change that has not been saved yet.

    Attributes:
        verb: ``"register"``, ``"set"``, ``"transition"``, ``"remove"``, or
            ``"record_result"``.
        resource: Canonical resource key, e.g. ``"hypothesis"``.
        identifier: ID of the entity to change. Not needed for
            ``"register"``, where it is part of the payload.
        payload: The entity's fields for ``"register"``, the changed ones
            for ``"set"``, ``{"status": ...}`` for ``"transition"``, and
            ``{"result", "git_sha", "result_date"}`` for
            ``"record_result"``.
    """

    verb: str
    resource: str
    identifier: str = ""
    payload: Mapping[str, object] = field(default_factory=dict)


@dataclass
class GatewayResult:
    """Stable result envelope returned by every gateway operation.

    Every public method on ``Gateway`` returns a ``GatewayResult``
    and never raises. Callers inspect ``status`` to determine success
    or failure before reading ``data``.

    Attributes:
        status: Outcome of the operation. Common values:
            ``"ok"``: success; ``"BLOCKED"``: domain invariant
            violation blocked the mutation; ``"error"``. Bad input
            (unknown resource, broken reference, missing required field).
        changed: ``True`` when the in-memory graph was modified as a result
            of this operation. Always ``False`` for ``dry_run=True`` calls
            and for read operations (``get``, ``list``, ``query``).
        message: Human-readable summary of the outcome. Suitable for
            logging or returning to a caller via CLI/MCP.
        findings: What this operation gave rise to: schema violations, or
            invariant and coverage findings that were not already true of
            the graph beforehand. ``Gateway.validate()`` returns everything.
        transaction_id: Opaque string produced by the ``TransactionLog``
            if one is configured, or ``None``. Uniquely identifies this
            mutation in the append-only log.
        data: Operation-specific result payload. ``get`` returns
            ``{"resource": {...}}``, as do mutations of one entity
            (``remove`` returns the entity as it was). ``list`` returns
            ``{"items": [...], "count": N}``. ``query`` returns
            ``{"result": ...}``. ``apply`` returns ``{"items": [...]}``
            with one ``{"resource_type", "resource"}`` per mutation.
    """

    status: str
    changed: bool
    message: str
    findings: list[Finding] = field(default_factory=list)
    transaction_id: str | None = None
    data: Mapping[str, object] | None = None


class Rejected(Exception):
    """A request was refused before it could make any difference.

    Attributes:
        message: What is wrong, and what to do instead.
        findings: The schema findings behind it, if any.
    """

    def __init__(self, message: str, findings: list[Finding] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.findings = findings or []


__all__ = ["GatewayResult", "Mutation", "Rejected"]
