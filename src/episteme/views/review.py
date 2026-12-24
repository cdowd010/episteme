"""Verdicts that are waiting for someone else to look at them.

Each comes with what a reviewer needs to judge it on one screen: the claim,
the outcome, the reason given, and the evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..epistemic.codec import serialize_value
from ..epistemic.criteria import Outcome, describe_predicted, outcome
from ..epistemic.evidence import (
    ADJUDICATED,
    awaiting_review,
    cited_ids,
    current_review,
    parties,
)
from ..epistemic.model import Prediction, Review
from ..epistemic.overview import overview_of
from ..epistemic.ports import EpistemicGraphPort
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
    """

    id: str
    description: str
    value: str
    status: str
    recorded_by: str | None
    cited: bool


@dataclass(frozen=True)
class Verdict:
    """A verdict on a prediction, laid out for review.

    Attributes:
        id: Prediction ID.
        status: ``confirmed``, ``stressed`` or ``refuted``.
        decided_by: Who wrote the rationale, if named.
        observable: What was measured.
        claim: What was predicted, e.g. ``"< 0.03"``.
        observed: What was observed, as text, or ``None``.
        outcome: Whether the outcome meets the claim, where they can be compared.
        reason: The rationale's text.
        evidence: The observations on the prediction.
        hypotheses: ID and statement of each hypothesis it follows from.
        review: The review of this verdict, if it has had one.
    """

    id: PredictionId
    status: str
    decided_by: str | None
    observable: str
    claim: str
    observed: str | None
    outcome: Outcome | None
    reason: str | None
    evidence: list[EvidenceLine] = field(default_factory=list)
    hypotheses: list[tuple[str, str]] = field(default_factory=list)
    review: Review | None = None


def review_queue(
    graph: EpistemicGraphPort, *, everything: bool = False, reviewer: str | None = None,
) -> list[Verdict]:
    """Return the verdicts that are waiting for a review, by ID.

    Args:
        graph: The epistemic graph.
        everything: Every verdict that has had no review, not only those that
            the party who recorded the evidence decided alone.
        reviewer: Leave out the verdicts this party decided or recorded
            evidence for, since they cannot review those.

    Returns:
        list[Verdict]: In order of prediction ID.
    """
    if everything:
        waiting = sorted(
            pid for pid, prediction in graph.predictions.items()
            if awaiting_review(graph, prediction) is not None
            or prediction.status in ADJUDICATED and current_review(prediction) is None
        )
    else:
        waiting = [note.about for note in overview_of(graph).first("awaiting_review")]
    graph.expect(("prediction", pid) for pid in waiting)
    return [
        lay_out(graph, graph.predictions[pid]) for pid in waiting
        if reviewer is None or reviewer not in parties(graph, graph.predictions[pid])
    ]


def lay_out(graph: EpistemicGraphPort, prediction: Prediction) -> Verdict:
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
        evidence=[
            EvidenceLine(
                id=obs.id,
                description=obs.description,
                value=describe_predicted(obs.value, obs.uncertainty),
                status=obs.status.value,
                recorded_by=obs.recorded_by,
                cited=obs.id in cited,
            )
            for oid in sorted(prediction.observations)
            if (obs := graph.observations.get(oid)) is not None
        ],
        hypotheses=[
            (hid, graph.hypotheses[hid].statement)
            for hid in sorted(prediction.hypothesis_ids) if hid in graph.hypotheses
        ],
        review=current_review(prediction),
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
