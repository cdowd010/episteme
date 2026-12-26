"""What holds for one kind of record only, when it is registered or changed.

The graph treats every kind alike: its links have to lead somewhere, the other
ends of them are kept up to date, and a status changes only as ``TRANSITIONS``
allows. What a kind has of its own is in a subclass of ``Rules`` here.
"""
from __future__ import annotations

import copy
from typing import TYPE_CHECKING

from .codec import COLLECTIONS, ENTITY_TYPES, resource_of
from .errors import BrokenReferenceError, CycleError, InvariantViolation
from .evidence import (
    ADJUDICATED, current_grounds, has_evidence, parameter_snapshot, pin_evidence,
    prediction_terms, require_a_value,
)
from .model import Analysis, Assumption, Hypothesis, Observation, PairwiseSeparation, Prediction, Review
from .reviews import TARGETS, target_of, verdict_hash
from .types import ConfidenceTier, EvidenceKind, MeasurementRegime, PredictionStatus, TRANSITIONS

if TYPE_CHECKING:
    from .graph import EpistemicGraph


class Rules:
    """The rules of a kind that has none of its own.

    Attributes:
        goes_along: Whether a record is removed along with what it links to,
            and does not merely lose the link.
    """

    goes_along = False

    def check(self, graph: EpistemicGraph, entity: object, old: object | None) -> None:
        """Refuse a record that cannot be as it is.

        Args:
            graph: The graph it is to go into. Everything it links to is there.
            entity: The record.
            old: What it takes the place of. ``None`` if it is new.

        Raises:
            EpistemicError: Saying what is wrong.
        """

    def check_status(self, entity: object) -> None:
        """Refuse a new status for want of what it calls for.

        Args:
            entity: The record, with its new status.

        Raises:
            InvariantViolation: Saying what is missing.
        """

    def settle(self, graph: EpistemicGraph, stored: object, old: object | None) -> None:
        """Fill in what the graph itself keeps on a record, in place.

        Args:
            graph: The new graph, which has the record already.
            stored: The record.
            old: What it took the place of. ``None`` if it is new.
        """

    def relink(self, entity: object, backlink: str, identifier: str, linked: bool) -> None:
        """Take note that another record links to this one, or no longer does, in place.

        Args:
            entity: The record that is linked to.
            backlink: Its field for links of this sort.
            identifier: The ID of the other record.
            linked: Whether it links here now.
        """
        others = getattr(entity, backlink)
        if linked:
            others.add(identifier)
        else:
            others.discard(identifier)


class DerivedRules(Rules):
    """Hypotheses and assumptions: they rest on others of their kind, but not on themselves."""

    def check(
        self, graph: EpistemicGraph, entity: Hypothesis | Assumption, old: object | None,
    ) -> None:
        registry = getattr(graph, COLLECTIONS[resource_of(entity)])
        seen: set[str] = set()
        waiting = list(entity.depends_on)
        while waiting:
            current = waiting.pop()
            if current == entity.id:
                raise CycleError(
                    f"{entity.id} would depend on itself, by way of a dependency cycle"
                )
            if current not in seen and current in registry:
                seen.add(current)
                waiting.extend(registry[current].depends_on)


class PredictionRules(Rules):
    """Predictions: a claim that makes sense, and a verdict that has something to go on."""

    def check(self, graph: EpistemicGraph, entity: Prediction, old: Prediction | None) -> None:
        if entity.tier == ConfidenceTier.FULLY_SPECIFIED and entity.free_params != 0:
            raise InvariantViolation(
                f"FULLY_SPECIFIED prediction {entity.id} has "
                f"{entity.free_params} free params (must be 0)"
            )
        overlap = entity.tests_assumptions & entity.conditional_on
        if overlap:
            raise InvariantViolation(
                f"Prediction {entity.id} cannot both test and condition "
                f"on the same assumptions: {sorted(overlap)}"
            )
        if entity.tier == ConfidenceTier.FIT_CHECK and entity.evidence_kind in {
            EvidenceKind.NOVEL_PREDICTION, EvidenceKind.RETRODICTION,
        }:
            raise InvariantViolation(
                f"FIT_CHECK prediction {entity.id} cannot have "
                f"evidence_kind={entity.evidence_kind.value}: only FIT_CONSISTENCY is valid"
            )

    def check_status(self, entity: Prediction) -> None:
        if entity.status not in ADJUDICATED:
            return
        refusal = f"Cannot transition prediction {entity.id} to {entity.status.value}: "
        regime = entity.measurement_regime
        if regime == MeasurementRegime.MEASURED and entity.observed is None:
            raise InvariantViolation(
                f"{refusal}MEASURED regime requires an observed value. Set 'status', 'observed' "
                f"and 'adjudication_rationale' in one call"
            )
        if regime == MeasurementRegime.BOUND_ONLY and entity.observed_bound is None:
            raise InvariantViolation(f"{refusal}BOUND_ONLY regime requires observed_bound")

    def settle(self, graph: EpistemicGraph, stored: Prediction, old: Prediction | None) -> None:
        _keep_place(graph, stored, old)
        stored.withdrawn_observations = set(old.withdrawn_observations) if old else set()
        stored.terms_at_evidence = old.terms_at_evidence if old else None
        if old and stored.terms_at_evidence is None and (has_evidence(old) or has_evidence(stored)):
            # Evidence that arrives together with a rewording is measured
            # against the wording before it.
            stored.terms_at_evidence = prediction_terms(old)
        stored.grounds = dict(old.grounds) if old else {}
        if stored.status in ADJUDICATED:
            stored.grounds = {**current_grounds(graph, stored), **stored.grounds}
        if old is None or stored.adjudication_rationale != old.adjudication_rationale:
            stored.adjudication_rationale = pin_evidence(graph, stored.adjudication_rationale)
        if stored.supersedes and (old is None or stored.supersedes != old.supersedes):
            self._mark_superseded(graph, stored.supersedes)

    def relink(self, entity: Prediction, backlink: str, identifier: str, linked: bool) -> None:
        super().relink(entity, backlink, identifier, linked)
        if not linked:
            entity.withdrawn_observations.add(identifier)
            return
        entity.withdrawn_observations.discard(identifier)
        if entity.terms_at_evidence is None:
            # The first evidence fixes what was claimed at that moment.
            entity.terms_at_evidence = prediction_terms(entity)

    @staticmethod
    def _mark_superseded(graph: EpistemicGraph, identifier: str) -> None:
        """Move a prediction that was replaced to SUPERSEDED, if it can still go there."""
        replaced = graph.predictions[identifier]
        if PredictionStatus.SUPERSEDED in TRANSITIONS["prediction"][replaced.status]:
            replaced = graph.predictions[identifier] = copy.deepcopy(replaced)
            replaced.status = PredictionStatus.SUPERSEDED


class AnalysisRules(Rules):
    """Analyses: a result is kept along with the parameters it was computed with."""

    def settle(self, graph: EpistemicGraph, stored: Analysis, old: Analysis | None) -> None:
        result = ("last_result", "last_result_sha", "last_result_date")
        if old and all(getattr(stored, name) == getattr(old, name) for name in result):
            stored.last_result_parameters = copy.deepcopy(old.last_result_parameters)
        elif stored.last_result is None:
            stored.last_result_parameters = {}
        else:
            stored.last_result_parameters = parameter_snapshot(graph, stored)


class ObservationRules(Rules):
    """Observations: something was observed."""

    def check(self, graph: EpistemicGraph, entity: Observation, old: Observation | None) -> None:
        require_a_value(entity)

    def settle(self, graph: EpistemicGraph, stored: Observation, old: Observation | None) -> None:
        _keep_place(graph, stored, old)


class SeparationRules(Rules):
    """Pairwise separations: they need two groups to keep apart."""

    def check(
        self, graph: EpistemicGraph, entity: PairwiseSeparation, old: PairwiseSeparation | None,
    ) -> None:
        if entity.group_a == entity.group_b:
            raise BrokenReferenceError("Pairwise separation requires two distinct groups")


class ReviewRules(Rules):
    """Reviews: each is about one thing, for good, and of the verdict there was then."""

    goes_along = True

    def check(self, graph: EpistemicGraph, entity: Review, old: Review | None) -> None:
        if old is None:
            self._check_new(graph, entity)
        elif any(getattr(old, name) != getattr(entity, name) for name in (*TARGETS, "agrees")):
            raise InvariantViolation(
                f"What review {old.id} is about, and whether it agrees, cannot be changed: "
                f"give a new review"
            )

    def settle(self, graph: EpistemicGraph, stored: Review, old: Review | None) -> None:
        if old is not None:
            stored.verdict, stored.verdict_status = old.verdict, old.verdict_status
        elif stored.prediction is not None:
            prediction = graph.predictions[stored.prediction]
            stored.verdict = verdict_hash(prediction)
            stored.verdict_status = prediction.status.value

    @staticmethod
    def _check_new(graph: EpistemicGraph, review: Review) -> None:
        """Refuse a review that says nothing, or something that makes no sense."""
        if sum(getattr(review, name) is not None for name in TARGETS) != 1:
            raise InvariantViolation(
                f"Review {review.id} has to name what it is about: one of {', '.join(TARGETS)}"
            )
        if not review.agrees and not (review.note or "").strip():
            raise InvariantViolation("Say why you disagree: give a note")
        resource, identifier = target_of(review)
        if resource == "prediction":
            status = graph.predictions[identifier].status
            if status not in ADJUDICATED:
                raise InvariantViolation(
                    f"{identifier} has no verdict to review: it is {status.value}"
                )
        elif review.agrees:
            raise InvariantViolation(
                f"{identifier} can only be objected to: agreeing with it is no evidence for it"
            )
        elif review.found is not None:
            raise InvariantViolation(
                f"'found' is a value to compare with a verdict, and {identifier} has none: "
                f"say it in the note"
            )


def _keep_place(
    graph: EpistemicGraph, stored: Prediction | Observation, old: Prediction | Observation | None,
) -> None:
    """Give a record its place in the order of registration, or leave it there."""
    if old is not None:
        stored.sequence = old.sequence
    else:
        stored.sequence = graph.last_sequence = graph.last_sequence + 1


RULES: dict[str, Rules] = {
    **dict.fromkeys(ENTITY_TYPES, Rules()),
    "hypothesis": DerivedRules(),
    "assumption": DerivedRules(),
    "prediction": PredictionRules(),
    "analysis": AnalysisRules(),
    "observation": ObservationRules(),
    "pairwise_separation": SeparationRules(),
    "review": ReviewRules(),
}
"""The rules of each kind of record."""


__all__ = ["RULES", "Rules"]
