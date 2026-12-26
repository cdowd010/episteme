"""What others make of the record: reviews of verdicts, and objections.

A review of a verdict says whether someone else agrees with it. It is of that
verdict: once the verdict changes, it no longer counts. A hypothesis, an
assumption or a discovery can be objected to. An objection stays open until
whoever raised it withdraws it, or what it is about gives way.

Pure functions. No I/O.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .codec import COLLECTIONS, content_hash
from .evidence import SETTLED, cited_ids, prediction_terms
from .model import EarlierReview, Prediction, Review
from .types import (
    AssumptionStatus, DiscoveryStatus, HypothesisStatus, ReviewId, ReviewStatus,
)

if TYPE_CHECKING:
    from .ports import EpistemicGraphPort

TARGETS = ("prediction", "hypothesis", "assumption", "discovery")
"""What a review can be about. Each is also the field that names it."""

_VERDICT = ("status", "observed", "observed_uncertainty", "observed_bound")

_GAVE_WAY = {
    "hypothesis": frozenset({HypothesisStatus.RETRACTED, HypothesisStatus.REVISED}),
    "assumption": frozenset({AssumptionStatus.FALSIFIED, AssumptionStatus.RETIRED}),
    "discovery": frozenset({DiscoveryStatus.ARCHIVED}),
}
"""Statuses that say that whoever objected had a point, or that it no longer matters."""


def verdict_hash(prediction: Prediction) -> str:
    """Return a hash of a prediction's verdict, and of the claim it is on.

    Args:
        prediction: The prediction.

    Returns:
        str: Changes with the status, the observed value, the evidence cited,
            what is held to be at fault, or the terms of the claim. Putting the reason into other words
            does not change it.
    """
    rationale = prediction.adjudication_rationale
    return content_hash({
        **{name: getattr(prediction, name) for name in _VERDICT},
        "evidence": sorted(rationale.evidence_refs) if rationale else [],
        "terms": prediction_terms(prediction),
        # Only if it is given, so that reviews from before there was one still count.
        **({"fault": rationale.fault} if rationale and rationale.fault else {}),
    })


def target_of(review: Review) -> tuple[str, str] | None:
    """Return what a review is about, as resource and ID.

    Args:
        review: The review.

    Returns:
        tuple[str, str] | None: For example ``("prediction", "P-001")``.
            ``None`` if it is about nothing, which the graph does not allow.
    """
    return next((
        (resource, identifier) for resource in TARGETS
        if (identifier := getattr(review, resource)) is not None
    ), None)


def reviews_of(graph: EpistemicGraphPort, resource: str, identifier: str) -> list[Review]:
    """Return the reviews of a record that still stand, the oldest first.

    Args:
        graph: The graph holding the reviews.
        resource: What was reviewed: one of ``TARGETS``.
        identifier: Its ID.

    Returns:
        list[Review]: Those that were not withdrawn, including reviews of an
            earlier verdict. A review that an earlier version of Episteme kept
            with the prediction has no ID.
    """
    found = [
        graph.reviews[owner_id]
        for owner, owner_id, _ in graph.referrers(resource, identifier) if owner == "review"
    ]
    if resource == "prediction" and graph.predictions[identifier].review is not None:
        found.append(_earlier(graph.predictions[identifier]))
    return sorted(
        (review for review in found if review.status == ReviewStatus.STANDING),
        key=lambda review: (str(review.date or ""), review.id),
    )


def counts(prediction: Prediction, review: Review) -> bool:
    """Whether a review is of the verdict as it is now.

    Args:
        prediction: The prediction that was reviewed.
        review: A review of it.
    """
    return review.verdict == verdict_hash(prediction)


def is_open(graph: EpistemicGraphPort, review: Review) -> bool:
    """Whether a review is an objection that still has to be dealt with.

    Args:
        graph: The graph holding what it is about.
        review: The review.

    Returns:
        bool: ``False`` if it agrees or was withdrawn, if the verdict is
            another one now, or if what it is about gave way.
    """
    target = target_of(review)
    if review.agrees or review.status != ReviewStatus.STANDING or target is None:
        return False
    resource, identifier = target
    if resource == "prediction":
        prediction = graph.predictions.get(identifier)
        return prediction is not None and prediction.status.value == review.verdict_status
    entity = getattr(graph, COLLECTIONS[resource]).get(identifier)
    return entity is not None and entity.status not in _GAVE_WAY[resource]


def state_of(graph: EpistemicGraphPort, review: Review) -> str | None:
    """Say in one word where a review stands, if there is anything to say.

    Args:
        graph: The graph holding what it is about.
        review: The review.

    Returns:
        str | None: ``"withdrawn"`` by whoever gave it. For an objection,
            ``"settled"`` if what it is about gave way, or else ``"answered"``
            or ``"open"``: an answered one is still open. ``None`` for a review
            that agrees.
    """
    if review.status == ReviewStatus.WITHDRAWN:
        return "withdrawn"
    if review.agrees:
        return None
    if not is_open(graph, review):
        return "settled"
    return "answered" if review.reply else "open"


def objections(graph: EpistemicGraphPort, resource: str, identifier: str) -> list[Review]:
    """Return the open objections to a record, the oldest first.

    Args:
        graph: The graph holding the reviews.
        resource: What was objected to: one of ``TARGETS``.
        identifier: Its ID.
    """
    return [
        review for review in reviews_of(graph, resource, identifier) if is_open(graph, review)
    ]


def decided_by(prediction: Prediction) -> str | None:
    """Return who decided a prediction, if that is on record."""
    rationale = prediction.adjudication_rationale
    return rationale.authored_by if rationale else None


def parties(graph: EpistemicGraphPort, prediction: Prediction) -> set[str | None]:
    """Return who decided a prediction and who recorded the evidence it was decided on.

    Args:
        graph: The graph holding the observations.
        prediction: The prediction.

    Returns:
        set[str | None]: Their names. ``None`` for whatever was recorded
            without one. If the verdict cites no observation, whoever recorded
            any on the prediction counts.
    """
    rationale = prediction.adjudication_rationale
    cited = prediction.observations & cited_ids(rationale) if rationale else set()
    return {decided_by(prediction)} | {
        obs.recorded_by for oid in cited or prediction.observations
        if (obs := graph.observations.get(oid)) is not None
    }


def awaiting_review(graph: EpistemicGraphPort, prediction: Prediction) -> str | None:
    """Say who decided a prediction, if nobody else has looked at the verdict yet.

    Nothing is reported for a verdict without a name on it, so work done
    without an ``agent_id`` is unaffected, nor for one that leaves the
    question open.

    Args:
        graph: The graph holding the reviews.
        prediction: The prediction.

    Returns:
        str | None: Who decided it, or ``None`` if the verdict needs no
            review or has had one.
    """
    author = decided_by(prediction)
    if prediction.status not in SETTLED or not author:
        return None
    reviewed = any(
        review.by != author and counts(prediction, review)
        for review in reviews_of(graph, "prediction", prediction.id)
    )
    return None if reviewed else author


def decided_alone(graph: EpistemicGraphPort, prediction: Prediction) -> bool:
    """Whether whoever decided a prediction also recorded all the evidence for it."""
    return parties(graph, prediction) == {decided_by(prediction)}


def _earlier(prediction: Prediction) -> Review:
    """Return the review that version 0.3 kept with a prediction, as one of today's.

    It lapsed whenever anything about the verdict changed, the reason included.
    """
    held: EarlierReview = prediction.review
    then = content_hash({
        **{name: getattr(prediction, name) for name in (*_VERDICT, "adjudication_rationale")},
        "terms": prediction_terms(prediction),
    })
    holds = held.verdict == then
    return Review(
        id=ReviewId(""), prediction=prediction.id, agrees=held.agrees, note=held.note,
        by=held.by, date=held.date,
        verdict=verdict_hash(prediction) if holds else held.verdict,
        verdict_status=prediction.status.value if holds else None,
    )


__all__ = [
    "TARGETS",
    "awaiting_review",
    "counts",
    "decided_alone",
    "decided_by",
    "is_open",
    "objections",
    "parties",
    "reviews_of",
    "state_of",
    "target_of",
    "verdict_hash",
]
