"""Where a project stands: what someone arriving at it needs to read first.

First what concerns the reader themselves, then what was found, then what the project holds and what it has dropped,
then what is waiting to be done. Short enough for an agent to read at the start
of every session. Each section holds the most telling entries, and says how
many it left out.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
import re

from ..epistemic.codec import COLLECTIONS
from ..epistemic.criteria import describe_predicted, outcome, outcomes
from ..epistemic.evidence import standing_observations
from ..epistemic.model import Discovery, Hypothesis, Objective, Prediction
from ..epistemic.overview import SETTLED, Overview, overview_of
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.reviews import decided_by, objections, target_of
from ..epistemic.types import Finding, HypothesisStatus, PredictionStatus, Severity
from .evidence import describe_evidence, evidence_summary
from .health import group_findings, summarize_findings
from .review import lay_out

SHOWN = 8
"""The most entries a section shows."""

_DISPUTES = 500
"""How many open objections to go through for those that concern the reader."""


@dataclass(frozen=True)
class Line:
    """One entry in a section of the brief.

    Attributes:
        id: The entity's ID.
        text: What it is, in a few words.
        detail: How it stands, if there is more to say.
        source: Whose claim it is, if the record says so, such as a paper's.
    """

    id: str
    text: str
    detail: str = ""
    source: str = ""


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


@dataclass(frozen=True)
class Reader:
    """Whom a brief is for.

    Attributes:
        name: Who they are.
        worked_on: What they have worked on, as ``"<resource>/<id>"``.
        news: What others have done to that since, latest first, as
            ``Gateway.news`` gives it.
    """

    name: str
    worked_on: Collection[str] = ()
    news: Iterable[Mapping[str, object]] = ()


def brief(
    graph: EpistemicGraphPort,
    findings: Iterable[Finding] = (),
    recent: Iterable[Mapping[str, object]] = (),
    *,
    reader: Reader | None = None,
    shown: int = SHOWN,
) -> Brief:
    """Say where a project stands.

    Args:
        graph: The epistemic graph.
        findings: The open findings, from validation.
        recent: Recent changes, latest first, as ``history`` gives them.
        reader: Whom it is for. What concerns them comes first.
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

    disputed = [note.about for note in overview.first("open_objections", shown)]
    sections = [
        _section("For you", _for_you(graph, overview, reader) if reader else [], shown),
        listed("Discoveries", "discoveries", "discovery", _discovery),
        listed("Aims", "aims", "objective", _aim),
        listed("Hypotheses", "hypotheses", "hypothesis", _hypothesis),
        listed("Dropped or replaced", "dropped_or_replaced", "hypothesis", _dropped),
        Section(
            "Open objections", [_objection(graph, identifier) for identifier in disputed],
            overview.count("open_objections") - len(disputed),
        ),
        listed("Inconclusive", "inconclusive", "prediction", _inconclusive),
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
            {
                "id": line.id, "text": line.text,
                **({"detail": line.detail} if line.detail else {}),
                **({"source": line.source} if line.source else {}),
            }
            for line in section.lines
        ]
        if section.more:
            data[f"more_{key}"] = section.more
    return data


# ── Sections ─────────────────────────────────────────────────────


def _section(title: str, lines: list[Line], shown: int) -> Section:
    return Section(title, lines[:shown], max(0, len(lines) - shown))


def _for_you(graph: EpistemicGraphPort, overview: Overview, reader: Reader) -> list[Line]:
    """Say what a reader has to answer, and what others have done to their work."""
    lines, told = [], set()
    for note in overview.first("open_objections", _DISPUTES):
        review = graph.reviews.get(note.about)
        if review is None:
            continue
        resource, about = target_of(review)
        theirs = f"{resource}/{about}" in reader.worked_on and review.by != reader.name
        if theirs and not review.reply:
            advice = f"`set` the `reply` of review {review.id}, or change what they object to"
        elif review.by == reader.name and review.reply:
            advice = "if that settles it, `transition` your review to \"withdrawn\""
        else:
            continue
        said = _objection(graph, review.id)
        lines.append(Line(review.id, said.text, f"{said.detail}: {advice}"))
        told |= {about, review.id}
    for change in reader.news:
        about = str(change.get("id"))
        if about in told:
            continue        # the latest says how it stands
        told.add(about)
        status = change["changes"].get("status")
        yours = [identifier for identifier in change["concerns"] if identifier != about]
        lines.append(Line(
            about,
            f"{change.get('who') or 'Someone'}: {_done(change)}"
            + (f", now {status[1]}" if status and status[1] else ""),
            ", ".join(filter(None, (
                f"bears on your {', '.join(yours[:3])}" if yours else "", _local(change.get("when")),
            ))),
        ))
    return lines


def _discovery(graph: EpistemicGraphPort, discovery: Discovery) -> Line:
    return Line(discovery.id, discovery.title, f"{discovery.date}: {_shortened(discovery.summary)}")


def _aim(graph: EpistemicGraphPort, objective: Objective) -> Line:
    return Line(objective.id, objective.title, objective.kind.value)


def _hypothesis(graph: EpistemicGraphPort, hypothesis: Hypothesis) -> Line:
    evidence = describe_evidence(evidence_summary(graph, hypothesis.id)).rstrip(".")
    status = "" if hypothesis.status == HypothesisStatus.ACTIVE else f"{hypothesis.status.value}. "
    return Line(hypothesis.id, hypothesis.statement, status + evidence, hypothesis.source or "")


def _dropped(graph: EpistemicGraphPort, hypothesis: Hypothesis) -> Line:
    """Say why a hypothesis is out of play: what replaced it, or what refuted it."""
    refuted = [
        prediction for owner, pid, _ in sorted(graph.referrers("hypothesis", hypothesis.id))
        if owner == "prediction"
        and (prediction := graph.predictions[pid]).status == PredictionStatus.REFUTED
    ]
    reasons = [f"replaced by {hypothesis.superseded_by}"] if hypothesis.superseded_by else []
    reasons += [f"{prediction.id} refuted: {_result(prediction)}" for prediction in refuted[:2]]
    if len(refuted) > 2:
        reasons.append(f"{len(refuted) - 2} more refuted")
    if not reasons:
        reasons = [f"{hypothesis.status.value}, though no prediction was refuted"]
    return Line(
        hypothesis.id, hypothesis.statement, "; ".join(reasons), hypothesis.source or "",
    )


def _objection(graph: EpistemicGraphPort, identifier: str) -> Line:
    """Say who objects to what, and whether that was answered."""
    review = graph.reviews.get(identifier) or next(
        held for held in objections(graph, "prediction", identifier) if not held.id
    )
    resource, about = target_of(review)
    if review.reply:
        answer = f"{review.replied_by or 'Someone'} replied: {_shortened(review.reply)}"
    else:
        author = decided_by(graph.predictions[about]) if resource == "prediction" else None
        answer = f"{author} has not replied" if author else "no reply yet"
    return Line(
        identifier, f"{review.by or 'Someone'} objects to {about}: {_shortened(review.note)}",
        answer,
    )


def _inconclusive(graph: EpistemicGraphPort, prediction: Prediction) -> Line:
    """Say why the evidence cannot tell, in the words given for it."""
    rationale = prediction.adjudication_rationale
    reasons = [_shortened(rationale.text)] if rationale else []
    if prediction.observed is not None:
        seen = describe_predicted(prediction.observed, prediction.observed_uncertainty)
        reasons.append(f"observed {seen}")
    return Line(prediction.id, _claim(prediction), "; ".join(reasons) or "no reason given")


def _result(prediction: Prediction) -> str:
    """Say how a prediction came out, in numbers if it can be, or in the words given for it."""
    reading = outcome(prediction)
    if reading is not None:
        return reading.text
    rationale = prediction.adjudication_rationale
    return _shortened(rationale.text) if rationale else "no reason given"


def _awaiting_verdict(graph: EpistemicGraphPort, prediction: Prediction) -> Line:
    """Say what the evidence on a pending prediction seems to say."""
    evidence = standing_observations(graph, prediction)
    seen = ", ".join(
        f"{obs.id} {describe_predicted(obs.value, obs.uncertainty)}" for obs in evidence
    )
    detail = f"observed {seen}"
    if len(evidence) == 1:
        for reading in outcomes(graph, prediction).values():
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


_LISTED_APART = re.compile(r"^[^:]* objects( \(\S+\))?: ")
"""What findings say that have a section of their own: open objections."""


def _problems(findings: list[Finding]) -> list[Line]:
    """CRITICAL and WARNING findings, those that say the same thing together."""
    lines = []
    for group in group_findings(
        f for f in findings
        if f.severity != Severity.INFO and not _LISTED_APART.search(f.message)
    ):
        where = [f.source.partition("/")[2] or f.source for f in group.findings]
        shown = ", ".join(where[:5]) + (f" and {len(where) - 5} more" if len(where) > 5 else "")
        lines.append(Line(group.severity.name, group.message, shown))
    return lines


def _recent(recent: Iterable[Mapping[str, object]]) -> list[Line]:
    return [
        Line(
            str(change.get("id") or ""),
            _done(change),
            " ".join(filter(None, (_local(change.get("when")), str(change.get("who") or "")))),
        )
        for change in recent
    ]


def _done(change: Mapping[str, object]) -> str:
    return str(change.get("operation", "")).replace("_", " ")


def _local(when: object) -> str:
    try:
        return local_time(str(when))
    except ValueError:
        return str(when or "")


def local_time(when: str) -> str:
    """Return a logged time in local time, to the minute, and say which that is."""
    here = datetime.fromisoformat(when).astimezone()
    sign, minutes = "+", int(here.utcoffset().total_seconds() // 60)
    if minutes < 0:
        sign, minutes = "-", -minutes
    hours, rest = divmod(minutes, 60)
    zone = f"UTC{sign}{hours}" + (f":{rest:02}" if rest else "") if minutes else "UTC"
    return f"{here:%Y-%m-%d %H:%M} {zone}"


def _shortened(text: str | None, most: int = 200) -> str:
    """Return the beginning of a text, on one line, cut between words."""
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " …"


# ── The headline ─────────────────────────────────────────────────


def _headline(graph: EpistemicGraphPort, overview: Overview, findings: list[Finding]) -> str:
    counts = {status.value: overview.count(status.value) for status in SETTLED}
    counts["pending"] = overview.count("awaiting_verdict") + overview.count("awaiting_evidence")
    counts["superseded"] = overview.count("superseded")
    counts["not yet testable"] = len(graph.predictions) - sum(counts.values())
    dropped = overview.count("dropped_or_replaced")
    stand = ", ".join(f"{number} {name}" for name, number in counts.items() if number)
    parts = [
        _count(len(graph.hypotheses), "hypothesis", "hypotheses")
        + (f", {dropped} dropped or replaced" if dropped else ""),
        _count(len(graph.predictions), "prediction", "predictions")
        + (f": {stand}" if stand else ""),
    ]
    waiting = overview.count("awaiting_review")
    if waiting:
        parts.append(_count(waiting, "verdict awaits review", "verdicts await review"))
    disputed = overview.count("open_objections")
    if disputed:
        parts.append(_count(disputed, "open objection", "open objections"))
    critical = sum(f.severity == Severity.CRITICAL for f in findings)
    if critical:
        parts.append(_count(critical, "critical problem", "critical problems"))
    return "; ".join(parts) + "."


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _claim(prediction: object) -> str:
    claim = describe_predicted(prediction.predicted, prediction.predicted_uncertainty)
    return f"{prediction.observable}: {claim}"


__all__ = ["Brief", "Line", "SHOWN", "Section", "brief", "format_brief", "local_time"]
