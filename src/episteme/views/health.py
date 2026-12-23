"""Health checks for the project.

Composes domain validation into a single structured health report.
The caller passes the already-loaded graph directly.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from ..epistemic.ports import EpistemicGraphPort, GraphValidator
from ..epistemic.types import Finding, Severity


@dataclass
class HealthReport:
    """Structured health report for an epistemic graph.

    Attributes:
        overall:  ``"HEALTHY"``, ``"WARNINGS"``, or ``"CRITICAL"``.
        findings: The open findings, sorted CRITICAL first.
        accepted_count: How many more have been accepted as they are.
    """
    overall: str
    findings: list[Finding] = field(default_factory=list)
    accepted_count: int = 0

    @property
    def critical_count(self) -> int:
        """Count CRITICAL findings."""
        return sum(1 for f in self.findings if f.severity == Severity.CRITICAL)

    @property
    def warning_count(self) -> int:
        """Count WARNING findings."""
        return sum(1 for f in self.findings if f.severity == Severity.WARNING)

    @property
    def info_count(self) -> int:
        """Count INFO findings."""
        return sum(1 for f in self.findings if f.severity == Severity.INFO)


def run_health_check(
    graph: EpistemicGraphPort,
    validator: GraphValidator,
) -> HealthReport:
    """Run domain invariant validation and return a structured report.

    Args:
        graph: The in-memory epistemic graph to validate.
        validator: Domain validator to run invariant checks.

    Returns:
        HealthReport: Structured report with overall status and findings.
    """
    return summarize_findings(validator.validate(graph))


def summarize_findings(findings: Iterable[Finding]) -> HealthReport:
    """Turn findings from any source into a structured report.

    Args:
        findings: The findings, for example from ``client.validate()``.

    Returns:
        HealthReport: The overall status, and the open findings sorted
            CRITICAL first, then WARNING, then INFO.
    """
    findings = list(findings)
    ordered = sorted(
        (f for f in findings if f.accepted is None),
        key=lambda f: _SEVERITY_ORDER.index(f.severity),
    )
    if any(f.severity == Severity.CRITICAL for f in ordered):
        overall = "CRITICAL"
    elif any(f.severity == Severity.WARNING for f in ordered):
        overall = "WARNINGS"
    else:
        overall = "HEALTHY"
    return HealthReport(overall, ordered, len(findings) - len(ordered))


def format_health_dict(report: HealthReport) -> dict[str, object]:
    """Serialize a ``HealthReport`` to a plain primitive mapping.

    Args:
        report: The report to serialize.

    Returns:
        dict[str, object]: ``overall``, the ``critical``, ``warning``,
            ``info`` and ``accepted`` counts, and the open ``findings``.
    """
    return {
        "overall": report.overall,
        "critical": report.critical_count,
        "warning": report.warning_count,
        "info": report.info_count,
        "accepted": report.accepted_count,
        "findings": format_findings(report.findings),
    }


def format_findings(findings: Iterable[Finding]) -> list[dict[str, str]]:
    """Serialize findings, with the severity by name.

    Args:
        findings: The findings to serialize.

    Returns:
        list[dict[str, str]]: ``code``, ``severity``, ``source`` and
            ``message`` each.
    """
    return [
        {
            "code": f.code, "severity": f.severity.name,
            "source": f.source, "message": f.message,
        }
        for f in findings
    ]


_SEVERITY_ORDER = (Severity.CRITICAL, Severity.WARNING, Severity.INFO)

__all__ = [
    "HealthReport",
    "format_findings",
    "format_health_dict",
    "run_health_check",
    "summarize_findings",
]
