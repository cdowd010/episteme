"""The protocols of the epistemic graph: for reading it, and for changing it as well."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from enum import Enum
from typing import TYPE_CHECKING, Protocol

from .model import (
    Acceptance,
    Analysis,
    Assumption,
    Experiment,
    Hypothesis,
    DeadEnd,
    Discovery,
    IndependenceGroup,
    Observation,
    PairwiseSeparation,
    Parameter,
    Prediction,
    Objective,
    Review,
)
from .types import (
    AcceptanceId,
    AnalysisId,
    AssumptionId,
    AssumptionSupportStatus,
    ExperimentId,
    HypothesisId,
    DeadEndId,
    DiscoveryId,
    IndependenceGroupId,
    ObservationId,
    ParameterId,
    ParameterImpact,
    PairwiseSeparationId,
    PredictionId,
    RefutationImpact,
    ObjectiveId,
    ReviewId,
)


if TYPE_CHECKING:
    from .overview import Overview


class GraphReader(Protocol):
    """The record as whoever only reads it sees it: the checks, the views, the queries.

    Storage can stand behind it: the collections may read a record only once
    it is asked for.

    Attributes:
        version: Monotonically increasing version counter. Zero for
            in-memory webs; moved on by the repository with each save, so
            that a session can tell whether another has saved since.
        hypotheses: Registry of all hypotheses, keyed by ``HypothesisId``.
        assumptions: Registry of all assumptions, keyed by
            ``AssumptionId``.
        predictions: Registry of all predictions, keyed by
            ``PredictionId``.
        objectives: Registry of all objectives, keyed by ``ObjectiveId``.
        discoveries: Registry of all discoveries, keyed by
            ``DiscoveryId``.
        analyses: Registry of all analyses, keyed by ``AnalysisId``.
        independence_groups: Registry of all independence groups, keyed
            by ``IndependenceGroupId``.
        pairwise_separations: Registry of all pairwise separation
            records, keyed by ``PairwiseSeparationId``.
        dead_ends: Registry of all dead end records, keyed by
            ``DeadEndId``.
        parameters: Registry of all parameters, keyed by
            ``ParameterId``.
        observations: Registry of all observations, keyed by
            ``ObservationId``.
        experiments: Registry of all experiments, keyed by
            ``ExperimentId``.
        acceptances: Registry of findings accepted as they are, keyed by
            ``AcceptanceId``.
        reviews: Registry of reviews and objections, keyed by ``ReviewId``.
    """

    version: int

    hypotheses: Mapping[HypothesisId, Hypothesis]
    assumptions: Mapping[AssumptionId, Assumption]
    predictions: Mapping[PredictionId, Prediction]
    objectives: Mapping[ObjectiveId, Objective]
    discoveries: Mapping[DiscoveryId, Discovery]
    analyses: Mapping[AnalysisId, Analysis]
    independence_groups: Mapping[IndependenceGroupId, IndependenceGroup]
    pairwise_separations: Mapping[PairwiseSeparationId, PairwiseSeparation]
    dead_ends: Mapping[DeadEndId, DeadEnd]
    parameters: Mapping[ParameterId, Parameter]
    observations: Mapping[ObservationId, Observation]
    experiments: Mapping[ExperimentId, Experiment]
    acceptances: Mapping[AcceptanceId, Acceptance]
    reviews: Mapping[ReviewId, Review]

    overview: Overview | None
    """The notes storage keeps on the graph as it was read from there, if it does."""

    # ── Links ─────────────────────────────────────────────────────

    def expect(self, records: Iterable[tuple[str, str]]) -> None:
        """Say which records are about to be read, so that storage can fetch them at once.

        Args:
            records: Resource and ID of each. They need not exist.
        """
        ...

    def referrers(self, resource: str, identifier: str) -> set[tuple[str, str, str]]:
        """Return the records that link to a record.

        What a check or a query needs in order to go from a record to the
        ones that name it, without reading every record. Storage that indexes
        links can answer it directly.

        Args:
            resource: The record's resource key, such as ``"hypothesis"``.
            identifier: The record's ID.

        Returns:
            set[tuple[str, str, str]]: ``(resource, ID, field)`` for each
                record whose ``field`` names this one. Backlinks, which the
                graph keeps, do not count; a verdict's ``evidence_refs`` do.
        """
        ...

    # ── Graph queries ─────────────────────────────────────────────

    def hypotheses_using_assumption(self, aid: AssumptionId) -> set[HypothesisId]:
        """Return the IDs of all hypotheses that directly reference this assumption.

        Args:
            aid: The assumption to search for in hypothesis ``assumptions`` sets.

        Returns:
            set[HypothesisId]: IDs of hypotheses whose ``assumptions`` contains ``aid``.
        """
        ...

    def hypothesis_lineage(self, cid: HypothesisId) -> set[HypothesisId]:
        """Return the transitive closure of a hypothesis's ``depends_on`` chain.

        The input hypothesis itself is NOT included in the result.

        Args:
            cid: The hypothesis whose ancestor chain to compute.

        Returns:
            set[HypothesisId]: All ancestor hypothesis IDs, excluding ``cid`` itself.
        """
        ...

    def assumption_lineage(self, cid: HypothesisId) -> set[AssumptionId]:
        """Return all assumptions reachable from a hypothesis and its ancestors.

        Expands through both hypothesis ``depends_on`` chains and assumption
        ``depends_on`` chains to capture every presupposed assumption.

        Args:
            cid: The hypothesis whose full assumption lineage to compute.

        Returns:
            set[AssumptionId]: All transitively reachable assumption IDs.
        """
        ...

    def prediction_implicit_assumptions(self, pid: PredictionId) -> set[AssumptionId]:
        """Return every assumption in the full derivation chain of a prediction.

        Combines assumptions from all hypothesis lineages, conditional_on
        chains, and transitive assumption depends_on chains.

        Args:
            pid: The prediction whose implicit assumptions to compute.

        Returns:
            set[AssumptionId]: All assumption IDs the prediction depends
                on. Empty set if the prediction does not exist.
        """
        ...

    def refutation_impact(self, pid: PredictionId) -> RefutationImpact:
        """Compute the blast radius when a prediction is refuted.

        Args:
            pid: The prediction to analyze.

        Returns:
            RefutationImpact: Typed result with ``hypothesis_ids`` (direct
                hypotheses), ``hypothesis_ancestors`` (transitive ancestors
                excluding direct hypotheses), ``implicit_assumptions`` (full
                assumption chain), and ``dependent_hypotheses`` and
                ``dependent_predictions`` (what else rests on the direct
                hypotheses). All fields are empty sets if the prediction does
                not exist.
        """
        ...

    def assumption_support_status(self, aid: AssumptionId) -> AssumptionSupportStatus:
        """Compute the dependency and test coverage of an assumption.

        Args:
            aid: The assumption to analyze.

        Returns:
            AssumptionSupportStatus: Typed result with ``direct_hypotheses``
                (hypotheses referencing this assumption),
                ``dependent_predictions`` (predictions whose derivation chain
                includes this assumption), and ``tested_by`` (predictions that
                explicitly test it). All fields are empty sets if the
                assumption does not exist.
        """
        ...

    def hypotheses_depending_on_hypothesis(self, cid: HypothesisId) -> set[HypothesisId]:
        """Return all hypotheses that transitively depend on this hypothesis.

        Args:
            cid: The hypothesis to trace forward from.

        Returns:
            set[HypothesisId]: All downstream hypothesis IDs. Does not include
                ``cid`` itself.
        """
        ...

    def predictions_depending_on_hypothesis(self, cid: HypothesisId) -> set[PredictionId]:
        """Return all predictions whose derivation chain includes this hypothesis.

        Args:
            cid: The hypothesis to trace forward from.

        Returns:
            set[PredictionId]: All prediction IDs whose ``hypothesis_ids``
                intersects with ``cid`` or its downstream dependents.
        """
        ...

    def parameter_impact(self, pid: ParameterId) -> ParameterImpact:
        """Compute the full blast radius of a parameter change.

        Args:
            pid: The parameter whose impact to compute.

        Returns:
            ParameterImpact: Typed result with ``stale_analyses``,
                ``constrained_hypotheses``, ``affected_hypotheses``, and
                ``affected_predictions``. All fields are empty sets if
                the parameter does not exist.
        """
        ...


class EpistemicGraphPort(GraphReader, Protocol):
    """The record as the Gateway sees it, which changes it too.

    Each method returns a new graph and leaves the old one as it was. Every
    kind of record goes through the same few of them. They refuse a change
    after which the record would not hold together.
    """

    def register(self, entity: object) -> EpistemicGraphPort:
        """Return a graph with a new record in it.

        Args:
            entity: The record, an instance of one of ``codec.ENTITY_TYPES``.

        Raises:
            DuplicateIdError: If its ID is taken.
            BrokenReferenceError: If it links to something that does not exist.
            CycleError: If it would depend on itself.
            InvariantViolation: If what it says cannot be.
        """
        ...

    def update(self, entity: object) -> EpistemicGraphPort:
        """Return a graph in which a record is replaced by one with the same ID.

        Args:
            entity: The record as it is to be.

        Raises:
            BrokenReferenceError: If there is no such record, or it links to
                something that does not exist.
            CycleError: If it would depend on itself.
            InvariantViolation: If what it says cannot be, or its status
                cannot change that way.
        """
        ...

    def transition(self, resource: str, identifier: str, status: Enum) -> EpistemicGraphPort:
        """Return a graph in which a record has another status.

        Args:
            resource: The record's resource key, such as ``"hypothesis"``.
            identifier: Its ID.
            status: The new status.

        Raises:
            BrokenReferenceError: If there is no such record.
            InvariantViolation: If its status cannot change that way.
        """
        ...

    def remove(self, resource: str, identifier: str) -> EpistemicGraphPort:
        """Return a graph without a record, and without the links to it.

        Args:
            resource: The record's resource key, such as ``"hypothesis"``.
            identifier: Its ID.

        Raises:
            BrokenReferenceError: If there is no such record, or others make
                no sense without it.
        """
        ...

    def record_analysis_result(
        self,
        anid: AnalysisId,
        result: object,
        *,
        git_sha: str | None = None,
        result_date: date | None = None,
        parameters: Mapping[ParameterId, object] | None = None,
    ) -> EpistemicGraphPort:
        """Record the output of a completed analysis run. Returns a new graph instance.

        Sets ``last_result``, ``last_result_sha``, and ``last_result_date``
        on the analysis, preserving all other fields.

        Args:
            anid: The analysis ID to update.
            result: The output value of the analysis run.
            git_sha: Optional git SHA of the analysis code at run time.
            result_date: Optional date when the result was recorded.
            parameters: State of the parameters it was computed with, as kept
                in ``last_result_parameters``. Defaults to their current one.

        Returns:
            EpistemicGraphPort: New graph with the analysis result recorded.

        Raises:
            BrokenReferenceError: If the analysis does not exist.
        """
        ...


__all__ = ["EpistemicGraphPort", "GraphReader"]
