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
        verb: ``"register"``, ``"set"``, ``"transition"``, ``"remove"``,
            ``"review"``, ``"record_result"``, or ``"record_run"``.
        resource: Canonical resource key, e.g. ``"hypothesis"``. For
            ``"review"``, what is reviewed, or nothing to go by the ID.
        identifier: ID of the entity to change. Not needed for
            ``"register"``, where it is part of the payload.
        payload: The entity's fields for ``"register"``, the changed ones
            for ``"set"``, ``{"status": ...}`` for ``"transition"``,
            ``{"agrees", "note", "found"}`` for ``"review"``, and ``{"result",
            "git_sha", "result_date"}`` for ``"record_result"``.
            ``"record_run"`` takes ``observations`` with it, or the fields of
            a single one (see ``Gateway.record_run``).
    """

    verb: str
    resource: str
    identifier: str = ""
    payload: Mapping[str, object] = field(default_factory=dict)

    @classmethod
    def read(cls, given: Mapping[str, object]) -> Mutation:
        """Read a mutation from a mapping.

        The ID may be called ``id``, as it is in the record, and the fields may
        be in ``payload``, in ``fields``, or beside the rest. Which of them are
        fields of that kind of entity is not looked at here.

        Args:
            given: The mapping.

        Returns:
            Mutation: What it asks for.

        Raises:
            Rejected: If it cannot be told what that is.
        """
        if not isinstance(given, Mapping):
            raise Rejected("Give each change as an object, with a verb, a resource and its fields")
        rest = dict(given)
        verb, resource = rest.pop("verb", None), rest.pop("resource", None)
        if not isinstance(verb, str):
            raise Rejected("Say in 'verb' what to do: register, set, transition, remove, review or record_run")
        payload: dict[str, object] = {}
        for name in ("payload", "fields"):
            fields = rest.pop(name, None)
            if not isinstance(fields, Mapping | None):
                raise Rejected(f"{name!r} has to be an object that holds the fields by name")
            payload.update(fields or {})
        named = {rest.pop(name) for name in ("identifier", "id", "analysis_id") if name in rest}
        if verb == "register" and named:
            named |= {payload["id"]} if payload.get("id") is not None else set()
            payload["id"] = next(iter(named))
        twice = sorted(name for name in rest if name in payload and payload[name] != rest[name])
        if twice or len(named) > 1:
            raise Rejected(f"{', '.join(twice) or 'The ID'} is given twice, and not the same")
        identifier = "" if verb == "register" or not named else str(next(iter(named)))
        if resource is None:
            resource = "analysis" if verb == "record_run" else ""
        return cls(verb, str(resource), identifier, {**payload, **rest})


@dataclass
class GatewayResult:
    """Stable result envelope returned by every gateway operation.

    Every public method on ``Gateway`` returns a ``GatewayResult``
    and never raises. Callers inspect ``status`` to determine success
    or failure before reading ``data``.

    Attributes:
        status: Outcome of the operation. ``"ok"``: success. ``"partial"``:
            some of a batch was applied, and ``data`` says what was left out.
            ``"BLOCKED"``: it would break a domain invariant. ``"error"``: bad
            input, such as an unknown resource or a missing field.
            ``"conflict"``: it would undo what someone else has written.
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
            with one ``{"verb", "resource_type", "resource"}`` per mutation,
            and ``left_out`` with what was not applied, and why.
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
        findings: The findings behind it, if any.
        status: The ``GatewayResult.status`` that says so.
        data: What whoever asked needs to see to put it right.
    """

    def __init__(
        self, message: str, findings: list[Finding] | None = None, *,
        status: str = "error", data: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.findings = findings or []
        self.status = status
        self.data = data


__all__ = ["GatewayResult", "Mutation", "Rejected"]
