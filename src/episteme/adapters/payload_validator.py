"""Dataclass-introspection-based payload validator.

Validates mutation payloads before the gateway constructs domain entities:
required fields are present and not blank, every field exists and is the
caller's to write, and every value can be stored.

This validator deliberately does not re-run domain invariant checks. Those
are the ``DomainValidator``'s responsibility.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
from difflib import get_close_matches

from ..epistemic.codec import (
    get_entity_class,
    has_no_default,
    is_transportable,
    managed_fields,
    serialize_value,
)
from ..epistemic.types import Finding, Severity


class SchemaPayloadValidator:
    """``PayloadValidator`` that inspects dataclass field defaults.

    A field is considered *required* when it has no default, unless its
    metadata says that it may be empty.  The validator reports one
    ``CRITICAL`` finding per problem.

    An unknown ``resource`` key also produces a single ``CRITICAL`` finding
    rather than raising an exception, so the gateway can surface it as a
    structured result.
    """

    def validate(
        self,
        resource: str,
        payload: Mapping[str, object],
        *,
        partial: bool = False,
    ) -> list[Finding]:
        """Return findings for anything in ``payload`` that cannot be recorded.

        Args:
            resource: Canonical resource key (e.g. ``"hypothesis"``).
            payload: Inbound mutation payload to validate.
            partial: ``True`` when the payload holds only the fields being
                changed, so that absent required fields are not an error.

        Returns:
            list[Finding]: One ``CRITICAL`` finding per problem.  Empty list
                means the payload passes schema checks.
        """
        try:
            entity_cls = get_entity_class(resource)
        except KeyError:
            return [
                Finding(
                    severity=Severity.CRITICAL,
                    source=f"payload/{resource}",
                    message=f"Unknown resource type: {resource!r}",
                )
            ]

        findings: list[Finding] = []

        def report(field: str, message: str) -> None:
            findings.append(Finding(Severity.CRITICAL, f"payload/{resource}/{field}", message))

        entity_fields = {f.name: f for f in fields(entity_cls)}  # type: ignore[arg-type]
        managed = managed_fields(resource)

        for name, f in entity_fields.items():
            if not has_no_default(f):
                continue
            can_do_without = f.metadata.get("may_be_empty")     # the graph says when
            if name not in payload:
                if not partial and not can_do_without:
                    report(name, f"Required field {name!r} is missing from the payload")
            elif payload[name] is None:
                if not can_do_without:
                    report(name, f"Required field {name!r} cannot be empty")
            elif isinstance(payload[name], str) and not payload[name].strip():
                report(name, f"Required field {name!r} cannot be blank")

        for name, value in payload.items():
            if name not in entity_fields:
                close = get_close_matches(name, entity_fields, n=1)
                hint = f" (did you mean {close[0]!r}?)" if close else ""
                report(name, f"{resource} has no field {name!r}{hint}")
            elif name in managed:
                report(name, f"Field {name!r} cannot be set: it is maintained by {managed[name]}")
            elif not is_transportable(serialize_value(value)):
                report(name, f"Field {name!r} has a value that cannot be stored: {value!r}")
        return findings
