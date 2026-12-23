"""Read-only validation orchestration.

Composes validators over an already-loaded epistemic graph and returns a
unified finding list.

Concrete deployment checks belong to the adapter that owns that
deployment, not to this generic control-plane module.
"""
from __future__ import annotations

from collections.abc import Iterable

from .check import check_refs
from ..epistemic.invariants import validate_all
from ..epistemic.ports import EpistemicGraphPort, GraphValidator
from ..epistemic.types import Finding


class DomainValidator:
    """``GraphValidator`` implementation that runs all domain invariants.

    Delegates to ``epistemic.invariants.validate_all`` which runs the
    full suite of semantic and coverage invariant checks on the graph.
    """

    def validate(self, graph: EpistemicGraphPort) -> list[Finding]:
        """Run all epistemic invariants and return findings.

        Args:
            graph: The epistemic graph to validate.

        Returns:
            list[Finding]: All findings from all invariant validators,
                ordered by the fixed validator execution order.
        """
        return validate_all(graph)


class ProjectValidator:
    """``GraphValidator`` that runs everything ``validate_project`` runs.

    The gateway uses the narrower ``DomainValidator`` on each write. This is
    the one to hand to on-demand consumers such as ``run_health_check``.

    Args:
        extra_validators: Additional validators to include.
    """

    def __init__(self, extra_validators: Iterable[GraphValidator] = ()) -> None:
        self._extra_validators = tuple(extra_validators)

    def validate(self, graph: EpistemicGraphPort) -> list[Finding]:
        """Run the full project validation and return findings.

        Args:
            graph: The epistemic graph to validate.

        Returns:
            list[Finding]: Combined findings from all validators.
        """
        return validate_project(graph, self._extra_validators)


def validate_project(
    graph: EpistemicGraphPort,
    extra_validators: Iterable[GraphValidator] = (),
) -> list[Finding]:
    """Run all validators on an epistemic graph.

    Combines link integrity (``check_refs``), the domain invariants
    (``DomainValidator``), and any validators the caller supplies.

    Responsibility: validation only. Loading the graph is the caller's
    responsibility via a GraphRepository adapter.

    Args:
        graph: The epistemic graph to validate.
        extra_validators: Additional validator instances to run after
            the default ones.

    Returns:
        list[Finding]: Combined findings from all validators.
    """
    findings = check_refs(graph) + DomainValidator().validate(graph)
    for validator in extra_validators:
        findings.extend(validator.validate(graph))
    return findings


__all__ = ["DomainValidator", "ProjectValidator", "validate_project"]
