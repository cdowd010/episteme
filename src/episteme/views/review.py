"""Verdicts that are waiting for someone else to look at them.

Each comes with what a reviewer needs to judge it on one screen: the claim,
the outcome, the reason given, and the evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..epistemic.codec import serialize_value
from ..epistemic.criteria import Outcome, describe_observed, describe_predicted, outcome
from ..epistemic.evidence import (
    ADJUDICATED,
    cited_ids,
    on_trust,
)
from ..epistemic.model import Prediction, Review
from ..epistemic.overview import overview_of
from ..epistemic.ports import GraphReader
from ..epistemic.reviews import counts, decided_by, is_open, parties, reviews_of
from ..epistemic.types import PredictionId


@dataclass(frozen=True)
class EvidenceLine:
    """One observation a verdict rests on.

    Attributes:
        id: Observation ID.
        description: What was observed.
        value: The value with its uncertainty, as text.
        status: Its status, e.g. ``"preliminary"``.
        recorded_by: Who recorded it.
        cited: Whether the verdict's rationale cites it.
        source: Where it comes from.
        source_read: How far that was read, if it is someone else's work.
        methodology: How it was made.
    """

    id: str
    description: str
    value: str
    status: str
    recorded_by: str | None
    cited: bool
    source: str | None = None
    source_read: str | None = None
    methodology: str | None = None


@dataclass(frozen=True)
class Verdict:
    """A verdict on a prediction, laid out for review.

    Attributes:
        id: Prediction ID.
        status: ``confirmed``, ``stressed``, ``refuted`` or ``inconclusive``.
        decided_by: Who wrote the rationale, if named.
        observable: What was measured.
        claim: What was predicted, e.g. ``"< 0.03"``.
        observed: What was observed, as text, or ``None``.
        outcome: Whether the outcome meets the claim, where they can be compared.
        reason: The rationale's text.
        evidence_kind: What was known when the claim was made, such as
            ``"novel_prediction"``.
        fault: What it holds to be at fault for a refutation, if not what the
            prediction follows from: ``derivation`` or ``test``.
        evidence: The observations on the prediction.
        hypotheses: ID and statement of each hypothesis it follows from.
        on_trust: The same of each assumption that everything hangs on, and
            that nothing tests.
        reviews: What others made of it: reviews of this verdict, and
            objections that are still open.
    """

    id: PredictionId
    status: str
    decided_by: str | None
    observable: str
    claim: str
    observed: str | None
    outcome: Outcome | None
    reason: str | None
    evidence_kind: str | None = None
    fault: str | None = None
    evidence: list[EvidenceLine] = field(default_factory=list)
    hypotheses: list[tuple[str, str]] = field(default_factory=list)
    on_trust: list[tuple[str, str]] = field(default_factory=list)
    reviews: list[Review] = field(default_factory=list)


def review_queue(
    graph: GraphReader, *, everything: bool = False, reviewer: str | None = None,
) -> list[Verdict]:
    """Return the verdicts that are waiting for a review.

    Args:
        graph: The epistemic graph.
        everything: Every verdict that has had no review, also those without
            a name on them and those that leave the question open.
        reviewer: Leave out the verdicts this party decided or recorded the
            evidence for, since they cannot review those.

    Returns:
        list[Verdict]: First those by whoever recorded all of the evidence,
            then the others, each in order of ID. With ``everything``, all of
            them in order of ID.
    """
    if everything:
        waiting = sorted(
            pid for pid, prediction in graph.predictions.items()
            if prediction.status in ADJUDICATED and not any(
                counts(prediction, review) and review.by != decided_by(prediction)
                for review in reviews_of(graph, "prediction", pid)
            )
        )
    else:
        waiting = [note.about for note in overview_of(graph).first("awaiting_review")]
    graph.expect(("prediction", pid) for pid in waiting)
    return [
        lay_out(graph, graph.predictions[pid]) for pid in waiting
        if reviewer is None or reviewer not in parties(graph, graph.predictions[pid])
    ]


def lay_out(graph: GraphReader, prediction: Prediction) -> Verdict:
    """Gather what a reviewer needs to judge one verdict.

    Args:
        graph: The epistemic graph.
        prediction: The prediction.

    Returns:
        Verdict: The verdict and what it rests on.
    """
    rationale = prediction.adjudication_rationale
    cited = cited_ids(rationale) if rationale else set()
    observed = (
        prediction.observed_bound if prediction.observed is None else prediction.observed
    )
    return Verdict(
        id=prediction.id,
        status=prediction.status.value,
        decided_by=rationale.authored_by if rationale else None,
        observable=prediction.observable,
        claim=describe_predicted(prediction.predicted, prediction.predicted_uncertainty),
        observed=None if observed is None else describe_predicted(
            observed, prediction.observed_uncertainty if prediction.observed is not None else None
        ),
        outcome=outcome(prediction),
        reason=rationale.text if rationale else None,
        evidence_kind=prediction.evidence_kind.value if prediction.evidence_kind else None,
        fault=rationale.fault.value if rationale and rationale.fault else None,
        evidence=[
            EvidenceLine(
                id=obs.id,
                description=obs.description,
                value=describe_observed(obs),
                status=obs.status.value,
                recorded_by=obs.recorded_by,
                cited=obs.id in cited,
                source=obs.source,
                source_read=obs.source_read.value if obs.source_read else None,
                methodology=obs.methodology,
            )
            for oid in sorted(prediction.observations)
            if (obs := graph.observations.get(oid)) is not None
        ],
        hypotheses=[
            (hid, graph.hypotheses[hid].statement)
            for hid in sorted(prediction.hypothesis_ids) if hid in graph.hypotheses
        ],
        on_trust=[
            (aid, assumption.statement)
            for aid in sorted(graph.prediction_implicit_assumptions(prediction.id))
            if (assumption := graph.assumptions.get(aid)) is not None and on_trust(assumption)
        ],
        reviews=[
            review for review in reviews_of(graph, "prediction", prediction.id)
            if counts(prediction, review) or is_open(graph, review)
        ],
    )


def format_verdict(verdict: Verdict) -> dict[str, object]:
    """Serialize a verdict, leaving out what is empty.

    Args:
        verdict: The verdict.

    Returns:
        dict[str, object]: Plain values.
    """
    data = serialize_value(verdict)
    if verdict.outcome is not None:
        data["outcome"] = {"met": verdict.outcome.met, "text": verdict.outcome.text}
    return {name: value for name, value in data.items() if value not in (None, [], {})}


__all__ = ["EvidenceLine", "Verdict", "format_verdict", "lay_out", "review_queue"]
