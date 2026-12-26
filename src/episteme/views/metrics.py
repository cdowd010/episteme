"""Epistemic-graph metric read models and computation.

Pure functions. No I/O, no side effects. Counts entities, computes
detailed prediction statistics, and identifies coverage gaps.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from ..epistemic.codec import COLLECTIONS
from ..epistemic.model import Prediction
from ..epistemic.ports import GraphReader
from ..epistemic.types import (
    AssumptionType,
    ConfidenceTier,
    EvidenceKind,
    HypothesisCategory,
    PredictionStatus,
    AssumptionStatus,
)


# ── Read models ──────────────────────────────────────────────────


@dataclass
class PredictionMetrics:
    """Aggregate statistics for predictions.

    Attributes:
        total: Total number of predictions in the graph.
        by_status: Count of predictions per ``PredictionStatus`` value.
        by_tier: Count of predictions per ``ConfidenceTier`` value.
        tier_a_confirmed: Number of Tier-A predictions with
            ``CONFIRMED`` status.
        tier_a_total: Total number of Tier-A predictions.
        confirmed_fits: How many of the confirmed predictions only agree with
            data they were fitted to.
        stressed: IDs of predictions with ``STRESSED`` status.
    """

    total: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    by_tier: dict[str, int] = field(default_factory=dict)
    tier_a_confirmed: int = 0
    tier_a_total: int = 0
    confirmed_fits: int = 0
    stressed: list[str] = field(default_factory=list)


@dataclass
class GraphMetrics:
    """Full metrics snapshot of an ``EpistemicGraph``.

    Provides entity counts for every collection plus detailed prediction
    metrics and coverage gap lists.

    Attributes:
        hypothesis_count: Number of hypotheses.
        assumption_count: Number of assumptions.
        analysis_count: Number of analyses.
        objective_count: Number of objectives.
        discovery_count: Number of discoveries.
        dead_end_count: Number of dead ends.
        parameter_count: Number of parameters.
        independence_group_count: Number of independence groups.
        pairwise_separation_count: Number of pairwise separations.
        observation_count: Number of observations.
        experiment_count: Number of experiments.
        acceptance_count: Number of findings accepted as they are.
        review_count: Number of reviews and objections.
        prediction_metrics: Detailed prediction aggregate stats.
        uncovered_quantitative_hypotheses: IDs of quantitative hypotheses that
            lack a covering prediction.
        empirical_assumptions_without_consequence: IDs of empirical
            assumptions that have no falsifiable consequence.
    """

    hypothesis_count: int = 0
    assumption_count: int = 0
    analysis_count: int = 0
    objective_count: int = 0
    discovery_count: int = 0
    dead_end_count: int = 0
    parameter_count: int = 0
    independence_group_count: int = 0
    pairwise_separation_count: int = 0
    observation_count: int = 0
    experiment_count: int = 0
    acceptance_count: int = 0
    review_count: int = 0
    prediction_metrics: PredictionMetrics = field(default_factory=PredictionMetrics)
    uncovered_quantitative_hypotheses: list[str] = field(default_factory=list)
    empirical_assumptions_without_consequence: list[str] = field(default_factory=list)


# ── Computation ──────────────────────────────────────────────────


def compute_metrics(graph: GraphReader) -> GraphMetrics:
    """Compute aggregate metrics from the epistemic graph.

    Pure function. No I/O, no side effects. Counts entities in every
    collection, computes detailed prediction statistics, and identifies
    coverage gaps.

    Args:
        graph: The epistemic graph to analyze.

    Returns:
        GraphMetrics: A complete metrics snapshot.
    """
    predictions = list(graph.predictions.values())
    tested = {hid for pred in predictions for hid in pred.hypothesis_ids}
    return GraphMetrics(
        **{f"{resource}_count": len(getattr(graph, collection))
           for resource, collection in COLLECTIONS.items() if resource != "prediction"},
        prediction_metrics=_prediction_metrics(predictions),
        uncovered_quantitative_hypotheses=[
            str(hypothesis.id) for hypothesis in graph.hypotheses.values()
            if hypothesis.category == HypothesisCategory.QUANTITATIVE and hypothesis.id not in tested
        ],
        empirical_assumptions_without_consequence=[
            str(assumption.id) for assumption in graph.assumptions.values()
            if assumption.type == AssumptionType.EMPIRICAL
            and not assumption.falsifiable_consequence
            and assumption.status not in (AssumptionStatus.FALSIFIED, AssumptionStatus.RETIRED)
        ],
    )


def _prediction_metrics(predictions: list[Prediction]) -> PredictionMetrics:
    """Count predictions by how they stand and how much they claim."""
    strict = [pred for pred in predictions if pred.tier == ConfidenceTier.FULLY_SPECIFIED]
    confirmed = [pred for pred in predictions if pred.status == PredictionStatus.CONFIRMED]
    return PredictionMetrics(
        total=len(predictions),
        by_status=dict(Counter(pred.status.value for pred in predictions)),
        by_tier=dict(Counter(pred.tier.value for pred in predictions)),
        tier_a_confirmed=sum(pred.status == PredictionStatus.CONFIRMED for pred in strict),
        tier_a_total=len(strict),
        confirmed_fits=sum(pred.evidence_kind == EvidenceKind.FIT_CONSISTENCY for pred in confirmed),
        stressed=[str(pred.id) for pred in predictions if pred.status == PredictionStatus.STRESSED],
    )


__all__ = [
    "PredictionMetrics",
    "GraphMetrics",
    "compute_metrics",
]
