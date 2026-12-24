"""Where a project stands: what someone arriving at it needs to read first.

Short enough for an agent to read at the start of every session. Each
section holds the most telling entries, and says how many it left out.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from ..epistemic.codec import COLLECTIONS
from ..epistemic.criteria import describe_predicted, outcome
from ..epistemic.evidence import standing_observations
from ..epistemic.model import Hypothesis, Objective, Prediction
from ..epistemic.overview import SETTLED, Overview, overview_of
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import Finding, HypothesisStatus, Severity
from .evidence import describe_evidence, evidence_summary
from .health import group_findings, summarize_findings
from .review import lay_out

SHOWN = 8
"""The most entries a section shows."""


@dataclass(frozen=True)
class Line:
    """One entry in a section of the brief.

    Attributes:
        id: The entity's ID.
        text: What it is, in a few words.
        detail: How it stands, if there is more to say.
    """

    id: str
    text: str
    detail: str = ""


@dataclass(frozen=True)
class Section:
    """A part of the brief.

    Attributes:
        title: What the section is about.
        lines: The entries shown.
        more: How many were left out.
    """

    title: str
    lines: list[Line] = field(default_factory=list)
    more: int = 0


@dataclass(frozen=True)
class Brief:
    """Where a project stands.

    Attributes:
        headline: One sentence on the whole.
        health: ``"HEALTHY"``, ``"WARNINGS"`` or ``"CRITICAL"``.
        sections: The sections that have something in them, in reading
            order.
    """

    headline: str
    health: str
    sections: list[Section] = field(default_factory=list)


def brief(
    graph: EpistemicGraphPort,
    findings: Iterable[Finding] = (),
    recent: Iterable[Mapping[str, object]] = (),
    *,
    shown: int = SHOWN,
) -> Brief:
    """Say where a project stands.

    Args:
        graph: The epistemic graph.
        findings: The open findings, from validation.
        recent: Recent changes, latest first, as ``history`` gives them.
        shown: The most entries a section shows.

    Returns:
        Brief: Sections without entries are left out.
    """
    findings, overview = list(findings), overview_of(graph)

    def listed(title: str, name: str, resource: str, line: Callable[..., Line]) -> Section:
        """Make a section of the first records on one of the lists."""
        first = [note.about for note in overview.first(name, shown)]
        graph.expect((resource, identifier) for identifier in first)
        collection = getattr(graph, COLLECTIONS[resource])
        lines = [line(graph, collection[identifier]) for identifier in first]
        return Section(title, lines, overview.count(name) - len(lines))

    sections = [
        listed("Aims", "aims", "objective", _aim),
        listed("Hypotheses", "hypotheses", "hypothesis", _hypothesis),
        listed("Awaiting a verdict", "awaiting_verdict", "prediction", _awaiting_verdict),
        listed("Awaiting evidence", "awaiting_evidence", "prediction", _awaiting_evidence),
        listed("Awaiting review", "awaiting_review", "prediction", _awaiting_review),
        _section("Problems", _problems(findings), shown),
        listed("Dead ends", "dead_ends", "dead_end", lambda _, found: Line(found.id, found.title)),
        _section("Recent changes", _recent(recent), shown),
    ]
    return Brief(
        headline=_headline(graph, overview, findings),
        health=summarize_findings(findings).overall,
        sections=[section for section in sections if section.lines],
    )


def format_brief(summary: Brief) -> dict[str, object]:
    """Serialize a brief, leaving out what is empty.

    Args:
        summary: The brief.

    Returns:
        dict[str, object]: ``headline``, ``health``, and a list per section
            keyed by its title in snake case, with ``more_<section>`` where
            entries were left out.
    """
    data: dict[str, object] = {"headline": summary.headline, "health": summary.health}
    for section in summary.sections:
        key = section.title.lower().replace(" ", "_")
        data[key] = [
            {"id": line.id, "text": line.text, **({"detail": line.detail} if line.detail else {})}
            for line in section.lines
        ]
        if section.more:
            data[f"more_{key}"] = section.more
    return data


# ── Sections ─────────────────────────────────────────────────────


def _section(title: str, lines: list[Line], shown: int) -> Section:
    return Section(title, lines[:shown], max(0, len(lines) - shown))


def _aim(graph: EpistemicGraphPort, objective: Objective) -> Line:
    return Line(objective.id, objective.title, objective.kind.value)


def _hypothesis(graph: EpistemicGraphPort, hypothesis: Hypothesis) -> Line:
    evidence = describe_evidence(evidence_summary(graph, hypothesis.id)).rstrip(".")
    status = "" if hypothesis.status == HypothesisStatus.ACTIVE else f"{hypothesis.status.value}. "
    return Line(hypothesis.id, hypothesis.statement, status + evidence)


def _awaiting_verdict(graph: EpistemicGraphPort, prediction: Prediction) -> Line:
    """Say what the evidence on a pending prediction seems to say."""
    evidence = standing_observations(graph, prediction)
    seen = ", ".join(
        f"{obs.id} {describe_predicted(obs.value, obs.uncertainty)}" for obs in evidence
    )
    detail = f"observed {seen}"
    if len(evidence) == 1:
        [latest] = evidence
        reading = outcome(replace(
            prediction, observed=latest.value, observed_uncertainty=latest.uncertainty,
        ))
        if reading is not None:
            detail = reading.text
    return Line(prediction.id, _claim(prediction), detail)


def _awaiting_evidence(graph: EpistemicGraphPort, prediction: Prediction) -> Line:
    return Line(prediction.id, _claim(prediction), ", ".join(sorted(prediction.hypothesis_ids)))


def _awaiting_review(graph: EpistemicGraphPort, prediction: Prediction) -> Line:
    verdict = lay_out(graph, prediction)
    return Line(
        verdict.id, f"{verdict.status} by {verdict.decided_by}",
        f"{verdict.observable}: {verdict.claim}"
        + (f", observed {verdict.observed}" if verdict.observed else ""),
    )


def _problems(findings: list[Finding]) -> list[Line]:
    """CRITICAL and WARNING findings, those that say the same thing together."""
    lines = []
    for group in group_findings(f for f in findings if f.severity != Severity.INFO):
        where = [f.source.partition("/")[2] or f.source for f in group.findings]
        shown = ", ".join(where[:5]) + (f" and {len(where) - 5} more" if len(where) > 5 else "")
        lines.append(Line(group.severity.name, group.message, shown))
    return lines


def _recent(recent: Iterable[Mapping[str, object]]) -> list[Line]:
    return [
        Line(
            str(change.get("id") or ""),
            str(change.get("operation", "")).replace("_", " "),
            " ".join(filter(None, (_local(change.get("when")), str(change.get("who") or "")))),
        )
        for change in recent
    ]


def _local(when: object) -> str:
    """A logged time in local time, to the minute, as ``episteme history`` shows it."""
    try:
        return f"{datetime.fromisoformat(str(when)).astimezone():%Y-%m-%d %H:%M}"
    except ValueError:
        return str(when or "")


# ── The headline ─────────────────────────────────────────────────


def _headline(graph: EpistemicGraphPort, overview: Overview, findings: list[Finding]) -> str:
    counts = {status.value: overview.count(status.value) for status in SETTLED}
    counts["pending"] = overview.count("awaiting_verdict") + overview.count("awaiting_evidence")
    stand = ", ".join(f"{number} {name}" for name, number in counts.items() if number)
    parts = [
        _count(overview.count("hypotheses"), "hypothesis", "hypotheses"),
        _count(len(graph.predictions), "prediction", "predictions")
        + (f": {stand}" if stand else ""),
    ]
    waiting = overview.count("awaiting_review")
    if waiting:
        parts.append(_count(waiting, "verdict awaits review", "verdicts await review"))
    critical = sum(f.severity == Severity.CRITICAL for f in findings)
    if critical:
        parts.append(_count(critical, "critical problem", "critical problems"))
    return "; ".join(parts) + "."


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _claim(prediction: object) -> str:
    claim = describe_predicted(prediction.predicted, prediction.predicted_uncertainty)
    return f"{prediction.observable}: {claim}"


__all__ = ["Brief", "Line", "SHOWN", "Section", "brief", "format_brief"]
