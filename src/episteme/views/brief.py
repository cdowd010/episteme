"""Where a project stands: what someone arriving at it needs to read first.

Short enough for an agent to read at the start of every session. Each
section holds the most telling entries, and says how many it left out.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from ..epistemic.criteria import describe_predicted, outcome
from ..epistemic.evidence import standing_observations
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import (
    DeadEndStatus,
    Finding,
    HypothesisStatus,
    ObjectiveStatus,
    PredictionStatus,
    Severity,
)
from .evidence import describe_evidence, evidence_summary
from .health import group_findings, summarize_findings
from .review import review_queue

SHOWN = 8
"""The most entries a section shows."""

_OPEN_AIMS = {ObjectiveStatus.ACTIVE, ObjectiveStatus.REFINED}
_SETTLED = {PredictionStatus.CONFIRMED, PredictionStatus.STRESSED, PredictionStatus.REFUTED}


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
    findings = list(findings)
    sections = [
        _section("Aims", _aims(graph), shown),
        _section("Hypotheses", _hypotheses(graph), shown),
        _section("Awaiting a verdict", _awaiting_verdict(graph), shown),
        _section("Awaiting evidence", _awaiting_evidence(graph), shown),
        _section("Awaiting review", _awaiting_review(graph), shown),
        _section("Problems", _problems(findings), shown),
        _section("Dead ends", _dead_ends(graph), shown),
        _section("Recent changes", _recent(recent), shown),
    ]
    return Brief(
        headline=_headline(graph, findings),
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


def _aims(graph: EpistemicGraphPort) -> list[Line]:
    return [
        Line(oid, objective.title, objective.kind.value)
        for oid, objective in sorted(graph.objectives.items())
        if objective.status in _OPEN_AIMS
    ]


def _hypotheses(graph: EpistemicGraphPort) -> list[Line]:
    """Those still in play, the active first."""
    order = {HypothesisStatus.ACTIVE: 0, HypothesisStatus.REVISED: 1, HypothesisStatus.DEFERRED: 2}
    lines = []
    for hid, hypothesis in sorted(
        graph.hypotheses.items(), key=lambda item: (order.get(item[1].status, 3), item[0])
    ):
        if hypothesis.status == HypothesisStatus.RETRACTED:
            continue
        evidence = describe_evidence(evidence_summary(graph, hid)).rstrip(".")
        status = "" if hypothesis.status == HypothesisStatus.ACTIVE else f"{hypothesis.status.value}. "
        lines.append(Line(hid, hypothesis.statement, status + evidence))
    return lines


def _awaiting_verdict(graph: EpistemicGraphPort) -> list[Line]:
    """Pending predictions that have evidence, with what it seems to say."""
    lines = []
    for pid, prediction in sorted(graph.predictions.items()):
        if prediction.status != PredictionStatus.PENDING:
            continue
        evidence = standing_observations(graph, prediction)
        if not evidence:
            continue
        seen = ", ".join(
            f"{obs.id} {describe_predicted(obs.value, obs.uncertainty)}" for obs in evidence
        )
        detail = f"observed {seen}"
        if len(evidence) == 1:
            latest = evidence[0]
            reading = outcome(replace(
                prediction, observed=latest.value, observed_uncertainty=latest.uncertainty,
            ))
            if reading is not None:
                detail = reading.text
        lines.append(Line(pid, _claim(prediction), detail))
    return lines


def _awaiting_evidence(graph: EpistemicGraphPort) -> list[Line]:
    return [
        Line(pid, _claim(prediction), ", ".join(sorted(prediction.hypothesis_ids)))
        for pid, prediction in sorted(graph.predictions.items())
        if prediction.status == PredictionStatus.PENDING
        and not standing_observations(graph, prediction)
    ]


def _awaiting_review(graph: EpistemicGraphPort) -> list[Line]:
    return [
        Line(
            verdict.id, f"{verdict.status} by {verdict.decided_by}",
            f"{verdict.observable}: {verdict.claim}"
            + (f", observed {verdict.observed}" if verdict.observed else ""),
        )
        for verdict in review_queue(graph)
    ]


def _problems(findings: list[Finding]) -> list[Line]:
    """CRITICAL and WARNING findings, those that say the same thing together."""
    lines = []
    for group in group_findings(f for f in findings if f.severity != Severity.INFO):
        where = [f.source.partition("/")[2] or f.source for f in group.findings]
        shown = ", ".join(where[:5]) + (f" and {len(where) - 5} more" if len(where) > 5 else "")
        lines.append(Line(group.severity.name, group.message, shown))
    return lines


def _dead_ends(graph: EpistemicGraphPort) -> list[Line]:
    return [
        Line(did, dead_end.title)
        for did, dead_end in sorted(graph.dead_ends.items())
        if dead_end.status == DeadEndStatus.ACTIVE
    ]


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


def _headline(graph: EpistemicGraphPort, findings: list[Finding]) -> str:
    predictions = list(graph.predictions.values())
    counts: dict[str, int] = {}
    for prediction in predictions:
        if prediction.status in _SETTLED:
            counts[prediction.status.value] = counts.get(prediction.status.value, 0) + 1
        elif prediction.status == PredictionStatus.PENDING:
            counts["pending"] = counts.get("pending", 0) + 1
    hypotheses = sum(h.status != HypothesisStatus.RETRACTED for h in graph.hypotheses.values())
    parts = [
        _count(hypotheses, "hypothesis", "hypotheses"),
        _count(len(predictions), "prediction", "predictions")
        + (": " + ", ".join(f"{n} {name}" for name, n in counts.items()) if counts else ""),
    ]
    waiting = len(review_queue(graph))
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
