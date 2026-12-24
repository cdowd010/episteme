"""Read-only validation orchestration.

Composes validators over an already-loaded epistemic graph and returns a
unified finding list.

Concrete deployment checks belong to the adapter that owns that
deployment, not to this generic control-plane module.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from .check import check_refs
from ..epistemic.invariants import check_change, validate_all
from ..epistemic.overview import FINDINGS, noted_finding, overview_of
from ..epistemic.ports import EpistemicGraphPort, GraphValidator
from ..epistemic.types import Finding, Severity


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

    def validate_change(
        self, before: EpistemicGraphPort, after: EpistemicGraphPort
    ) -> tuple[list[Finding], list[Finding]]:
        """Return the findings a change may alter, before and after it.

        Checks only the records the change can reach (see
        ``epistemic.invariants.check_change``).

        Args:
            before: The graph before the change.
            after: The graph after it.

        Returns:
            tuple[list[Finding], list[Finding]]: Those findings, before and after.
        """
        return check_change(before, after)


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
    *,
    thorough: bool = True,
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
        thorough: Whether to go through the graph even if storage has kept
            the findings (see ``epistemic.overview``).

    Returns:
        list[Finding]: Combined findings from all validators. Those that
            someone has accepted have the reason in ``accepted``.
    """
    if thorough or graph.overview is None:
        findings = check_refs(graph) + DomainValidator().validate(graph)
    else:
        findings = [noted_finding(note) for note in overview_of(graph).first(FINDINGS)]
    for validator in extra_validators:
        findings.extend(validator.validate(graph))
    return mark_accepted(graph, findings)


def mark_accepted(graph: EpistemicGraphPort, findings: Iterable[Finding]) -> list[Finding]:
    """Note on each finding why it was accepted, if it was.

    A CRITICAL finding is never marked: it has to be resolved.

    Args:
        graph: The graph that holds the acceptances.
        findings: The findings.

    Returns:
        list[Finding]: All of the findings, in the same order.
    """
    reasons = {(a.source, a.finding): a.reason for a in graph.acceptances.values()}
    return [
        f if f.severity == Severity.CRITICAL
        or (reason := reasons.get((f.source, f.message))) == f.accepted
        else replace(f, accepted=reason)
        for f in findings
    ]


__all__ = ["DomainValidator", "ProjectValidator", "mark_accepted", "validate_project"]
