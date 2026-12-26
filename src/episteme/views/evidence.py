"""Per-hypothesis evidence summary view.

Assembles the full evidence picture for a single hypothesis: its
predictions with their statuses and observations, the assumption
foundation (with criticality and test coverage), linked analyses
and their staleness, and motivating objectives.

Three things are kept apart that are easily added up:

- a hypothesis's own evidence, and that of the hypotheses derived from it,
- predictions that passed a test, and models that were fitted to the data,
- several confirmations, and several independent ones.

Pure functions. No I/O, no side effects.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from ..epistemic import links, reviews
from ..epistemic.criteria import Outcome, describe_predicted, outcome
from ..epistemic.evidence import on_trust, stale_parameters
from ..epistemic.invariants import separated
from ..epistemic.model import Prediction
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import (
    AnalysisId,
    AssumptionId,
    AssumptionStatus,
    ConfidenceTier,
    Criticality,
    EvidenceKind,
    HypothesisId,
    HypothesisStatus,
    IndependenceGroupId,
    ObservationId,
    ObservationStatus,
    ObjectiveKind,
    PredictionId,
    PredictionStatus,
    ObjectiveId,
    ObjectiveStatus,
)


# ── Read models ──────────────────────────────────────────────────


@dataclass
class ObservationDetail:
    """Summary of a single observation bearing on a prediction.

    Attributes:
        id: Observation identifier.
        description: Human-readable description.
        status: Observation lifecycle status.
    """

    id: ObservationId
    description: str
    status: ObservationStatus


@dataclass
class PredictionDetail:
    """Evidence detail for a single prediction linked to the hypothesis.

    Attributes:
        id: Prediction identifier.
        observable: What is being measured or observed.
        status: Current lifecycle status.
        tier: Confidence classification.
        evidence_kind: Temporal/methodological classification.
        predicted: The predicted value or outcome.
        observed: The observed value (if any).
        independence_group: The line of evidence it belongs to, if stated.
        observations: Observations bearing on this prediction.
        claim: What it predicts, as people write it, e.g. ``"< 0.03"``.
        outcome: Whether what was observed meets the claim, where the two
            can be compared.
    """

    id: PredictionId
    observable: str
    status: PredictionStatus
    tier: ConfidenceTier
    evidence_kind: EvidenceKind
    predicted: object
    observed: object
    independence_group: IndependenceGroupId | None = None
    observations: list[ObservationDetail] = field(default_factory=list)
    claim: str = ""
    outcome: Outcome | None = None


@dataclass
class Standing:
    """Where a set of predictions stands. Every prediction is in one list.

    Attributes:
        confirmed: Came out as predicted, and could have come out otherwise.
        fitted: Confirmed, but only in that they agree with data they were
            tuned to. That says little about whether the hypothesis is true.
        stressed: In tension with the evidence.
        inconclusive: The evidence there is cannot tell.
        refuted: Contradicted by the evidence.
        open: Not decided yet, or not testable yet.
        superseded: Replaced by a later prediction.
    """

    confirmed: list[PredictionId] = field(default_factory=list)
    fitted: list[PredictionId] = field(default_factory=list)
    stressed: list[PredictionId] = field(default_factory=list)
    inconclusive: list[PredictionId] = field(default_factory=list)
    refuted: list[PredictionId] = field(default_factory=list)
    open: list[PredictionId] = field(default_factory=list)
    superseded: list[PredictionId] = field(default_factory=list)


@dataclass
class AssumptionDetail:
    """Evidence detail for an assumption in the hypothesis's foundation.

    Attributes:
        id: Assumption identifier.
        statement: Human-readable text.
        criticality: How load-bearing the assumption is.
        tested_by: Prediction IDs that explicitly test this assumption.
        direct: Whether the hypothesis directly references this
            assumption (as opposed to inheriting it transitively).
        status: Whether it still holds, as far as anyone knows.
        on_trust: Whether everything hangs on it, and nothing tests it.
    """

    id: AssumptionId
    statement: str
    criticality: Criticality
    tested_by: list[PredictionId] = field(default_factory=list)
    direct: bool = True
    status: AssumptionStatus = AssumptionStatus.ACTIVE
    on_trust: bool = False


@dataclass
class AnalysisDetail:
    """Evidence detail for a linked analysis.

    Attributes:
        id: Analysis identifier.
        has_result: Whether a result has been recorded.
        stale: Whether a parameter the analysis uses has changed since
            its result was recorded. ``False`` if it has no result.
    """

    id: AnalysisId
    has_result: bool
    stale: bool


@dataclass
class ObjectiveDetail:
    """Summary of a motivating objective.

    Attributes:
        id: Objective identifier.
        title: Human-readable name.
        kind: The type of objective.
        status: Current lifecycle status.
    """

    id: ObjectiveId
    title: str
    kind: ObjectiveKind
    status: ObjectiveStatus


@dataclass
class ObjectionDetail:
    """An objection that is still open.

    Attributes:
        id: ID of the review that raises it, or empty if version 0.3 kept it
            with the prediction.
        about: ID of what is objected to.
        by: Who objects.
        note: Why.
        state: ``"open"``, or ``"answered"`` if there is a reply.
        reply: What was replied.
    """

    id: str
    about: str
    by: str | None
    note: str | None
    state: str | None
    reply: str | None = None


@dataclass
class EvidenceSummary:
    """Complete evidence picture for a single hypothesis.

    Attributes:
        hypothesis_id: The hypothesis this summary describes.
        hypothesis_statement: The human-readable hypothesis text.
        hypothesis_status: Current lifecycle status.
        own: Where the predictions made from this hypothesis stand.
        inherited: The same for predictions made only from hypotheses that
            depend on this one. A refuted one can speak against this
            hypothesis too. A confirmed one supports it only indirectly.
        independent_lines: The confirmed predictions in ``own``, divided into
            groups that are independent of each other. Those without an
            independence group are left out.
        predictions: The predictions in ``own``, with observation details.
        assumptions: Full assumption foundation (direct and transitive),
            with criticality and test coverage.
        analyses: Linked analyses with staleness flags.
        objectives: Motivating objectives.
        retracted_foundations: Hypotheses it is derived from that have been
            retracted.
        earlier_wordings: Hypotheses it took the place of.
        earlier: Where the predictions made from those stand. They were tests
            of what those said, not of this one.
        objections: Those still open to the hypothesis, to the verdicts on its
            own predictions, and to its assumptions.
    """

    hypothesis_id: HypothesisId
    hypothesis_statement: str
    hypothesis_status: HypothesisStatus
    own: Standing = field(default_factory=Standing)
    inherited: Standing = field(default_factory=Standing)
    independent_lines: list[list[PredictionId]] = field(default_factory=list)
    predictions: list[PredictionDetail] = field(default_factory=list)
    assumptions: list[AssumptionDetail] = field(default_factory=list)
    analyses: list[AnalysisDetail] = field(default_factory=list)
    objectives: list[ObjectiveDetail] = field(default_factory=list)
    retracted_foundations: list[HypothesisId] = field(default_factory=list)
    earlier_wordings: list[HypothesisId] = field(default_factory=list)
    earlier: Standing = field(default_factory=Standing)
    objections: list[ObjectionDetail] = field(default_factory=list)


# ── Builder ──────────────────────────────────────────────────────

_PLACE = {
    PredictionStatus.CONFIRMED: "confirmed",
    PredictionStatus.STRESSED: "stressed",
    PredictionStatus.INCONCLUSIVE: "inconclusive",
    PredictionStatus.REFUTED: "refuted",
    PredictionStatus.PENDING: "open",
    PredictionStatus.NOT_YET_TESTABLE: "open",
    PredictionStatus.SUPERSEDED: "superseded",
}


def evidence_summary(
    graph: EpistemicGraphPort,
    hid: HypothesisId,
) -> EvidenceSummary:
    """Assemble a complete evidence picture for a hypothesis.

    Composes existing graph queries into a single read model that shows
    what predictions exist, how they stand, what assumptions underpin
    them, and whether linked analyses are fresh.

    Args:
        graph: The epistemic graph to query.
        hid: The hypothesis to summarise.

    Returns:
        EvidenceSummary: The assembled evidence picture.

    Raises:
        KeyError: If the hypothesis does not exist in the graph.
    """
    hypothesis = graph.get_hypothesis(hid)
    if hypothesis is None:
        raise KeyError(hid)

    # ── Predictions ───────────────────────────────────────────────
    affected = sorted(graph.predictions_depending_on_hypothesis(hid))
    graph.expect(("prediction", pid) for pid in affected)
    predictions = [graph.predictions[pid] for pid in affected]
    own = [pred for pred in predictions if hid in pred.hypothesis_ids]
    graph.expect(("observation", oid) for pred in own for oid in pred.observations)
    standing = _standing(own)
    prediction_details = [
        PredictionDetail(
            id=pred.id,
            observable=pred.observable,
            status=pred.status,
            tier=pred.tier,
            evidence_kind=pred.evidence_kind,
            predicted=pred.predicted,
            observed=pred.observed,
            independence_group=pred.independence_group,
            observations=[
                ObservationDetail(id=obs.id, description=obs.description, status=obs.status)
                for oid in sorted(pred.observations)
                if (obs := graph.observations.get(oid)) is not None
            ],
            claim=describe_predicted(pred.predicted, pred.predicted_uncertainty),
            outcome=outcome(pred),
        )
        for pred in own
    ]

    # ── Assumptions ───────────────────────────────────────────────
    direct_aids = hypothesis.assumptions
    all_aids = graph.assumption_lineage(hid)

    assumption_details: list[AssumptionDetail] = []
    for aid in sorted(all_aids):
        assumption = graph.get_assumption(aid)
        if assumption is None:
            continue
        assumption_details.append(
            AssumptionDetail(
                id=assumption.id,
                statement=assumption.statement,
                criticality=assumption.criticality,
                tested_by=sorted(assumption.tested_by),
                direct=aid in direct_aids,
                status=assumption.status,
                on_trust=on_trust(assumption),
            )
        )

    # ── Analyses ──────────────────────────────────────────────────
    analysis_details: list[AnalysisDetail] = []
    for anid in sorted(hypothesis.analyses):
        analysis = graph.analyses.get(anid)
        if analysis is None:
            continue
        analysis_details.append(
            AnalysisDetail(
                id=analysis.id,
                has_result=analysis.last_result is not None,
                stale=bool(stale_parameters(graph, analysis)),
            )
        )

    # ── Objectives ────────────────────────────────────────────────
    objective_details: list[ObjectiveDetail] = []
    for tid in sorted(hypothesis.objectives):
        objective = graph.objectives.get(tid)
        if objective is not None:
            objective_details.append(
                ObjectiveDetail(id=objective.id, title=objective.title, kind=objective.kind, status=objective.status)
            )

    # ── Earlier wordings ──────────────────────────────────────────
    replaced = links.ids(graph, ("hypothesis", hid), links.EARLIER, "hypothesis") - {hid}
    tested_before = set().union(*(
        links.ids(graph, ("hypothesis", old), "~hypothesis_ids", "prediction") for old in replaced
    )) - {pred.id for pred in own}

    return EvidenceSummary(
        hypothesis_id=hid,
        hypothesis_statement=hypothesis.statement,
        hypothesis_status=hypothesis.status,
        own=standing,
        inherited=_standing(pred for pred in predictions if hid not in pred.hypothesis_ids),
        independent_lines=_independent_lines(graph, standing.confirmed),
        predictions=prediction_details,
        assumptions=assumption_details,
        analyses=analysis_details,
        objectives=objective_details,
        retracted_foundations=sorted(
            parent for parent in graph.hypothesis_lineage(hid)
            if (found := graph.hypotheses.get(parent)) is not None
            and found.status == HypothesisStatus.RETRACTED
        ),
        earlier_wordings=sorted(replaced),
        earlier=_standing(graph.predictions[pid] for pid in sorted(tested_before)),
        objections=[
            ObjectionDetail(
                id=review.id, about=about, by=review.by, note=review.note,
                state=reviews.state_of(graph, review), reply=review.reply,
            )
            for resource, about in (
                ("hypothesis", hid), *(("prediction", pred.id) for pred in own),
                *(("assumption", detail.id) for detail in assumption_details),
            )
            for review in reviews.objections(graph, resource, about)
        ],
    )


def describe_evidence(summary: EvidenceSummary) -> str:
    """Say in one or two sentences how the evidence for a hypothesis stands.

    Args:
        summary: The evidence for the hypothesis.

    Returns:
        str: What its own predictions show, then those of derived hypotheses,
            then those of earlier wordings, then what it rests on that no
            longer holds, or that everything hangs on and nothing tests, then
            what someone objects to.
    """
    text = _in_words(summary.own, _independence_in_words(summary)) or "no predictions"
    text = text[0].upper() + text[1:] + "."
    inherited = _in_words(summary.inherited)
    if inherited:
        text += f" Hypotheses that depend on it: {inherited}."
    earlier = _in_words(summary.earlier)
    if earlier:
        text += f" Under earlier wordings ({', '.join(summary.earlier_wordings)}): {earlier}."
    shaky = [f"{hid} (retracted)" for hid in summary.retracted_foundations] + [
        f"{assumption.id} ({assumption.status.value})" for assumption in summary.assumptions
        if assumption.status in (AssumptionStatus.FALSIFIED, AssumptionStatus.QUESTIONED)
    ] + [
        f"{assumption.id} (load-bearing, and untested)" for assumption in summary.assumptions
        if assumption.on_trust and assumption.status == AssumptionStatus.ACTIVE
    ]
    if shaky:
        text += f" Rests on {', '.join(shaky)}."
    disputed = sorted({objection.about for objection in summary.objections})
    return f"{text} Someone objects to {', '.join(disputed)}." if disputed else text


# ── Private helpers ───────────────────────────────────────────────


def _standing(predictions: Iterable[Prediction]) -> Standing:
    standing = Standing()
    for prediction in predictions:
        place = _PLACE[prediction.status]
        if place == "confirmed" and prediction.evidence_kind is EvidenceKind.FIT_CONSISTENCY:
            place = "fitted"
        getattr(standing, place).append(prediction.id)
    return standing


def _independent_lines(
    graph: EpistemicGraphPort, confirmed: Iterable[PredictionId]
) -> list[list[PredictionId]]:
    """Divide predictions into groups that nothing connects.

    Two independence groups count as one line if no separation says why they
    are independent, or if they rest on the same observation.
    """
    by_group: dict[IndependenceGroupId, list[PredictionId]] = {}
    for pid in confirmed:
        group = graph.predictions[pid].independence_group
        if group is not None:
            by_group.setdefault(group, []).append(pid)

    def observations(group: IndependenceGroupId) -> set[ObservationId]:
        return set().union(*(graph.predictions[pid].observations for pid in by_group[group]))

    lines: list[list[IndependenceGroupId]] = []
    for group in sorted(by_group):
        connected = [
            line for line in lines if any(
                not separated(graph, group, other)
                or observations(group) & observations(other)
                for other in line
            )
        ]
        lines = [line for line in lines if line not in connected]
        lines.append([group, *(member for line in connected for member in line)])
    return sorted(sorted(pid for group in line for pid in by_group[group]) for line in lines)


def _in_words(standing: Standing, about_confirmed: str = "") -> str:
    parts = []
    for name in (
        "confirmed", "refuted", "stressed", "inconclusive", "fitted", "open", "superseded",
    ):
        count = len(getattr(standing, name))
        if count:
            label = "fitted to the data" if name == "fitted" else name
            note = f" ({about_confirmed})" if name == "confirmed" and about_confirmed else ""
            parts.append(f"{count} {label}{note}")
    return ", ".join(parts)


def _independence_in_words(summary: EvidenceSummary) -> str:
    """Say how far several confirmations are independent of each other."""
    lines = len(summary.independent_lines)
    unstated = len(summary.own.confirmed) - sum(map(len, summary.independent_lines))
    if len(summary.own.confirmed) < 2:
        return ""
    if not lines:
        return "nothing says whether they are independent"
    text = f"{lines} independent lines of evidence" if lines > 1 else "one line of evidence"
    return f"{text}, {unstated} without an independence group" if unstated else text


__all__ = [
    "AnalysisDetail",
    "AssumptionDetail",
    "EvidenceSummary",
    "ObjectionDetail",
    "ObjectiveDetail",
    "ObservationDetail",
    "PredictionDetail",
    "Standing",
    "describe_evidence",
    "evidence_summary",
]
