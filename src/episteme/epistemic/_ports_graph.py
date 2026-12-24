"""Epistemic aggregate and repository protocols."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Protocol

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
)
from .types import (
    AcceptanceId,
    AnalysisId,
    AssumptionId,
    AssumptionStatus,
    AssumptionSupportStatus,
    ExperimentId,
    ExperimentStatus,
    HypothesisId,
    HypothesisStatus,
    DeadEndId,
    DeadEndStatus,
    DiscoveryId,
    DiscoveryStatus,
    IndependenceGroupId,
    ObservationId,
    ObservationStatus,
    ParameterId,
    ParameterImpact,
    PairwiseSeparationId,
    PredictionId,
    PredictionStatus,
    RefutationImpact,
    ObjectiveId,
    ObjectiveStatus,
)


class EpistemicGraphPort(Protocol):
    """Dependency-inversion point for the epistemic graph aggregate.

    Any implementation that satisfies this protocol. An in-memory
    ``EpistemicGraph``, a DB-backed proxy, or a test double. Can be used
    wherever an epistemic graph is required. The ``Gateway`` and all
    control-plane code depend on this protocol rather than the concrete
    ``EpistemicGraph`` class.

    Every mutation method returns a NEW graph instance. Callers must
    replace their reference with the return value. The old instance is
    never modified.

    Attributes:
        version: Monotonically increasing version counter. Zero for
            in-memory webs; incremented by the repository on each save.
            Used for optimistic concurrency control.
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

    # ── Links ─────────────────────────────────────────────────────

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

    # ── Point lookups ─────────────────────────────────────────────

    def get_hypothesis(self, cid: HypothesisId) -> Hypothesis | None:
        """Return a hypothesis by ID, or ``None`` if it does not exist.

        Args:
            cid: The hypothesis identifier to look up.

        Returns:
            Hypothesis | None: The hypothesis instance, or ``None`` if not found.
        """
        ...

    def get_assumption(self, aid: AssumptionId) -> Assumption | None:
        """Return an assumption by ID, or ``None`` if it does not exist.

        Args:
            aid: The assumption identifier to look up.

        Returns:
            Assumption | None: The assumption instance, or ``None`` if
                not found.
        """
        ...

    def get_prediction(self, pid: PredictionId) -> Prediction | None:
        """Return a prediction by ID, or ``None`` if it does not exist.

        Args:
            pid: The prediction identifier to look up.

        Returns:
            Prediction | None: The prediction instance, or ``None`` if
                not found.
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
                excluding direct hypotheses), and ``implicit_assumptions``
                (full assumption chain). All fields are empty sets if the
                prediction does not exist.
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

    # ── Registration mutations ────────────────────────────────────

    def register_hypothesis(self, hypothesis: Hypothesis) -> EpistemicGraphPort:
        """Register a new hypothesis. Returns a new graph instance.

        Args:
            hypothesis: The hypothesis to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered hypothesis.

        Raises:
            DuplicateIdError: If ``hypothesis.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
            CycleError: If ``depends_on`` would create a cycle.
        """
        ...

    def register_assumption(self, assumption: Assumption) -> EpistemicGraphPort:
        """Register a new assumption. Returns a new graph instance.

        Args:
            assumption: The assumption to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered assumption.

        Raises:
            DuplicateIdError: If ``assumption.id`` already exists.
            BrokenReferenceError: If any ``depends_on`` ID does not exist.
            CycleError: If ``depends_on`` would create a cycle.
        """
        ...

    def register_prediction(self, prediction: Prediction) -> EpistemicGraphPort:
        """Register a new prediction. Returns a new graph instance.

        Args:
            prediction: The prediction to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered prediction.

        Raises:
            DuplicateIdError: If ``prediction.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        ...

    def register_analysis(self, analysis: Analysis) -> EpistemicGraphPort:
        """Register a new analysis reference. Returns a new graph instance.

        Args:
            analysis: The analysis to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered analysis.

        Raises:
            DuplicateIdError: If ``analysis.id`` already exists.
            BrokenReferenceError: If any ``uses_parameters`` ID does not exist.
        """
        ...

    def register_objective(self, objective: Objective) -> EpistemicGraphPort:
        """Register a new objective. Returns a new graph instance.

        Args:
            objective: The objective to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered objective.

        Raises:
            DuplicateIdError: If ``objective.id`` already exists.
            BrokenReferenceError: If any referenced hypothesis or prediction ID
                does not exist.
        """
        ...

    def register_independence_group(self, group: IndependenceGroup) -> EpistemicGraphPort:
        """Register a new independence group. Returns a new graph instance.

        Args:
            group: The group to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered group.

        Raises:
            DuplicateIdError: If ``group.id`` already exists.
            BrokenReferenceError: If any lineage hypothesis or assumption ID
                does not exist.
        """
        ...

    def register_discovery(self, discovery: Discovery) -> EpistemicGraphPort:
        """Register a new discovery. Returns a new graph instance.

        Args:
            discovery: The discovery to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered discovery.

        Raises:
            DuplicateIdError: If ``discovery.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        ...

    def register_dead_end(self, dead_end: DeadEnd) -> EpistemicGraphPort:
        """Register a new dead end record. Returns a new graph instance.

        Args:
            dead_end: The dead end to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered dead end.

        Raises:
            DuplicateIdError: If ``dead_end.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        ...

    def register_parameter(self, parameter: Parameter) -> EpistemicGraphPort:
        """Register a new parameter. Returns a new graph instance.

        Args:
            parameter: The parameter to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered parameter.

        Raises:
            DuplicateIdError: If ``parameter.id`` already exists.
        """
        ...

    def register_acceptance(self, acceptance: Acceptance) -> EpistemicGraphPort:
        """Record that a finding is accepted as it is. Returns a new graph instance.

        Raises:
            DuplicateIdError: If ``acceptance.id`` already exists.
        """
        ...

    def update_acceptance(self, new_acceptance: Acceptance) -> EpistemicGraphPort:
        """Replace an acceptance's fields. Returns a new graph instance.

        Raises:
            BrokenReferenceError: If the acceptance does not exist.
        """
        ...

    def remove_acceptance(self, acid: AcceptanceId) -> EpistemicGraphPort:
        """Remove an acceptance. Returns a new graph instance.

        Raises:
            BrokenReferenceError: If the acceptance does not exist.
        """
        ...

    def add_pairwise_separation(self, sep: PairwiseSeparation) -> EpistemicGraphPort:
        """Register a pairwise independence separation. Returns a new graph instance.

        Both referenced groups must already exist and must be distinct.

        Args:
            sep: The separation record to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the separation record.

        Raises:
            DuplicateIdError: If ``sep.id`` already exists.
            BrokenReferenceError: If either group does not exist or both
                groups are the same.
        """
        ...

    def register_observation(self, observation: Observation) -> EpistemicGraphPort:
        """Register a new observation. Returns a new graph instance.

        Validates that all referenced predictions, hypotheses, assumptions, and
        experiment exist. Updates ``Prediction.observations`` and
        ``Experiment.observations`` backlinks.

        Args:
            observation: The observation to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered observation.

        Raises:
            DuplicateIdError: If ``observation.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        ...

    def register_experiment(self, experiment: Experiment) -> EpistemicGraphPort:
        """Register a new experiment. Returns a new graph instance.

        Validates that all referenced predictions and assumptions exist.
        The ``observations`` field is a backlink and is ignored on registration.

        Args:
            experiment: The experiment to add. Must have a unique ``id``.

        Returns:
            EpistemicGraphPort: New graph containing the registered experiment.

        Raises:
            DuplicateIdError: If ``experiment.id`` already exists.
            BrokenReferenceError: If any ``predictions_tested`` or
                ``assumptions_tested`` ID does not exist.
        """
        ...

    # ── Update mutations ──────────────────────────────────────────

    def update_hypothesis(self, new_hypothesis: Hypothesis) -> EpistemicGraphPort:
        """Replace a hypothesis's fields. Returns a new graph instance.

        The new hypothesis must share the same ``id`` as an existing hypothesis.
        Bidirectional links are updated by diffing old vs new references.

        Args:
            new_hypothesis: The updated hypothesis. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated hypothesis.

        Raises:
            BrokenReferenceError: If the hypothesis does not exist or if any
                newly referenced ID does not exist.
            CycleError: If the updated ``depends_on`` would create a cycle.
        """
        ...

    def update_assumption(self, new_assumption: Assumption) -> EpistemicGraphPort:
        """Replace an assumption's fields. Returns a new graph instance.

        Backlinks ``used_in_hypotheses`` and ``tested_by`` are preserved.

        Args:
            new_assumption: The updated assumption. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated assumption.

        Raises:
            BrokenReferenceError: If the assumption does not exist or if
                any ``depends_on`` ID does not exist.
            CycleError: If the updated ``depends_on`` would create a cycle.
        """
        ...

    def update_prediction(self, new_prediction: Prediction) -> EpistemicGraphPort:
        """Replace a prediction's fields. Returns a new graph instance.

        Bidirectional links with assumptions and independence groups are
        updated by diffing old vs new references.

        Args:
            new_prediction: The updated prediction. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated prediction.

        Raises:
            BrokenReferenceError: If the prediction does not exist or if
                any newly referenced ID does not exist.
        """
        ...

    def update_parameter(self, new_parameter: Parameter) -> EpistemicGraphPort:
        """Replace a parameter's fields. Returns a new graph instance.

        The ``used_in_analyses`` backlink is preserved from the existing record.

        Args:
            new_parameter: The updated parameter. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated parameter.

        Raises:
            BrokenReferenceError: If the parameter does not exist.
        """
        ...

    def update_analysis(self, new_analysis: Analysis) -> EpistemicGraphPort:
        """Replace an analysis's fields. Returns a new graph instance.

        ``hypotheses_covered`` is preserved; ``Parameter.used_in_analyses``
        backlinks are updated by diffing old vs new ``uses_parameters``.

        Args:
            new_analysis: The updated analysis. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated analysis.

        Raises:
            BrokenReferenceError: If the analysis does not exist or if
                any ``uses_parameters`` ID does not exist.
        """
        ...

    def update_objective(self, new_objective: Objective) -> EpistemicGraphPort:
        """Replace an objective's fields. Returns a new graph instance.

        Args:
            new_objective: The updated objective. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated objective.

        Raises:
            BrokenReferenceError: If the objective does not exist or if any
                referenced hypothesis or prediction ID does not exist.
        """
        ...

    def update_independence_group(self, new_group: IndependenceGroup) -> EpistemicGraphPort:
        """Replace an independence group's annotation fields. Returns a new graph instance.

        ``member_predictions`` backlink is preserved from the existing record.

        Args:
            new_group: The updated group. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated group.

        Raises:
            BrokenReferenceError: If the group does not exist or if any
                lineage ID does not exist.
        """
        ...

    def update_pairwise_separation(self, new_sep: PairwiseSeparation) -> EpistemicGraphPort:
        """Replace a pairwise separation record's fields. Returns a new graph instance.

        Args:
            new_sep: The updated separation. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated separation record.

        Raises:
            BrokenReferenceError: If the separation does not exist, if
                either group does not exist, or if both groups are the same.
        """
        ...

    def update_discovery(self, new_discovery: Discovery) -> EpistemicGraphPort:
        """Replace a discovery's fields. Returns a new graph instance.

        Args:
            new_discovery: The updated discovery. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated discovery.

        Raises:
            BrokenReferenceError: If the discovery does not exist or if
                any referenced ID does not exist.
        """
        ...

    def update_dead_end(self, new_dead_end: DeadEnd) -> EpistemicGraphPort:
        """Replace a dead end's fields. Returns a new graph instance.

        Args:
            new_dead_end: The updated dead end. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated dead end.

        Raises:
            BrokenReferenceError: If the dead end does not exist or if
                any referenced ID does not exist.
        """
        ...

    def update_observation(self, new_observation: Observation) -> EpistemicGraphPort:
        """Replace an observation's fields. Returns a new graph instance.

        Diffs ``predictions`` links and updates ``Prediction.observations``
        backlinks accordingly. Also diffs the ``experiment`` link and updates
        ``Experiment.observations`` backlinks.

        Args:
            new_observation: The updated observation. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated observation.

        Raises:
            BrokenReferenceError: If the observation does not exist or if
                any referenced ID does not exist.
        """
        ...

    def update_experiment(self, new_experiment: Experiment) -> EpistemicGraphPort:
        """Replace an experiment's fields. Returns a new graph instance.

        The ``observations`` backlink is preserved from the existing record.

        Args:
            new_experiment: The updated experiment. Must match an existing ``id``.

        Returns:
            EpistemicGraphPort: New graph with the updated experiment.

        Raises:
            BrokenReferenceError: If the experiment does not exist or if any
                ``predictions_tested`` or ``assumptions_tested`` ID does not exist.
        """
        ...

    # ── Status transitions ────────────────────────────────────────

    def transition_prediction(self, pid: PredictionId, new_status: PredictionStatus) -> EpistemicGraphPort:
        """Change a prediction's lifecycle status. Returns a new graph instance.

        Args:
            pid: The prediction ID to transition.
            new_status: The target ``PredictionStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated prediction status.

        Raises:
            BrokenReferenceError: If the prediction does not exist.
        """
        ...

    def transition_dead_end(self, did: DeadEndId, new_status: DeadEndStatus) -> EpistemicGraphPort:
        """Change a dead end's lifecycle status. Returns a new graph instance.

        Args:
            did: The dead end ID to transition.
            new_status: The target ``DeadEndStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated dead end status.

        Raises:
            BrokenReferenceError: If the dead end does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        ...

    def transition_hypothesis(self, cid: HypothesisId, new_status: HypothesisStatus) -> EpistemicGraphPort:
        """Change a hypothesis's lifecycle status. Returns a new graph instance.

        Args:
            cid: The hypothesis ID to transition.
            new_status: The target ``HypothesisStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated hypothesis status.

        Raises:
            BrokenReferenceError: If the hypothesis does not exist.
        """
        ...

    def transition_objective(self, tid: ObjectiveId, new_status: ObjectiveStatus) -> EpistemicGraphPort:
        """Change an objective's lifecycle status. Returns a new graph instance.

        Args:
            tid: The objective ID to transition.
            new_status: The target ``ObjectiveStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated objective status.

        Raises:
            BrokenReferenceError: If the objective does not exist.
        """
        ...

    def transition_discovery(self, did: DiscoveryId, new_status: DiscoveryStatus) -> EpistemicGraphPort:
        """Change a discovery's lifecycle status. Returns a new graph instance.

        Args:
            did: The discovery ID to transition.
            new_status: The target ``DiscoveryStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated discovery status.

        Raises:
            BrokenReferenceError: If the discovery does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        ...

    def transition_assumption(self, aid: AssumptionId, new_status: AssumptionStatus) -> EpistemicGraphPort:
        """Change an assumption's lifecycle status. Returns a new graph instance.

        Args:
            aid: The assumption ID to transition.
            new_status: The target ``AssumptionStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated assumption status.

        Raises:
            BrokenReferenceError: If the assumption does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        ...

    def transition_observation(self, oid: ObservationId, new_status: ObservationStatus) -> EpistemicGraphPort:
        """Change an observation's lifecycle status. Returns a new graph instance.

        Args:
            oid: The observation ID to transition.
            new_status: The target ``ObservationStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated observation status.

        Raises:
            BrokenReferenceError: If the observation does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        ...

    def transition_experiment(self, eid: ExperimentId, new_status: ExperimentStatus) -> EpistemicGraphPort:
        """Change an experiment's lifecycle status. Returns a new graph instance.

        Args:
            eid: The experiment ID to transition.
            new_status: The target ``ExperimentStatus`` value.

        Returns:
            EpistemicGraphPort: New graph with the updated experiment status.

        Raises:
            BrokenReferenceError: If the experiment does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        ...

    # ── Result recording ──────────────────────────────────────────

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

    # ── Removal mutations ─────────────────────────────────────────

    def remove_prediction(self, pid: PredictionId) -> EpistemicGraphPort:
        """Remove a prediction from the graph. Returns a new graph instance.

        Tears down backlinks and scrubs soft references in objectives,
        dead ends, and discoveries.

        Args:
            pid: The prediction ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the prediction.

        Raises:
            BrokenReferenceError: If the prediction does not exist.
        """
        ...

    def remove_hypothesis(self, cid: HypothesisId) -> EpistemicGraphPort:
        """Remove a hypothesis from the graph. Returns a new graph instance.

        Raises if any hypothesis or prediction still hard-references this hypothesis.
        Callers must first update or remove all referencing entities.

        Args:
            cid: The hypothesis ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the hypothesis.

        Raises:
            BrokenReferenceError: If the hypothesis does not exist or is still
                referenced by other hypotheses or predictions.
        """
        ...

    def remove_assumption(self, aid: AssumptionId) -> EpistemicGraphPort:
        """Remove an assumption from the graph. Returns a new graph instance.

        Raises if any hypothesis, prediction, or other assumption still
        references this assumption.

        Args:
            aid: The assumption ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the assumption.

        Raises:
            BrokenReferenceError: If the assumption does not exist or is
                still referenced by other entities.
        """
        ...

    def remove_parameter(self, pid: ParameterId) -> EpistemicGraphPort:
        """Remove a parameter from the graph. Returns a new graph instance.

        Raises if any analysis still references this parameter.

        Args:
            pid: The parameter ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the parameter.

        Raises:
            BrokenReferenceError: If the parameter does not exist or is
                still used by analyses.
        """
        ...

    def remove_analysis(self, anid: AnalysisId) -> EpistemicGraphPort:
        """Remove an analysis from the graph. Returns a new graph instance.

        Raises if any hypothesis or prediction still hard-references this analysis.

        Args:
            anid: The analysis ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the analysis.

        Raises:
            BrokenReferenceError: If the analysis does not exist or is
                still referenced by hypotheses or predictions.
        """
        ...

    def remove_independence_group(self, gid: IndependenceGroupId) -> EpistemicGraphPort:
        """Remove an independence group from the graph. Returns a new graph instance.

        Raises if any prediction or pairwise separation still references
        this group.

        Args:
            gid: The independence group ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the group.

        Raises:
            BrokenReferenceError: If the group does not exist or is still
                referenced by predictions or separations.
        """
        ...

    def remove_objective(self, tid: ObjectiveId) -> EpistemicGraphPort:
        """Remove an objective from the graph. Returns a new graph instance.

        Objectives are leaf entities. Removal is always structurally safe.

        Args:
            tid: The objective ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the objective.

        Raises:
            BrokenReferenceError: If the objective does not exist.
        """
        ...

    def remove_discovery(self, did: DiscoveryId) -> EpistemicGraphPort:
        """Remove a discovery from the graph. Returns a new graph instance.

        Discoveries are leaf entities. Removal is always structurally safe.

        Args:
            did: The discovery ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the discovery.

        Raises:
            BrokenReferenceError: If the discovery does not exist.
        """
        ...

    def remove_dead_end(self, did: DeadEndId) -> EpistemicGraphPort:
        """Remove a dead end from the graph. Returns a new graph instance.

        Dead ends are leaf entities. Removal is always structurally safe.

        Args:
            did: The dead end ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the dead end.

        Raises:
            BrokenReferenceError: If the dead end does not exist.
        """
        ...

    def remove_pairwise_separation(self, sid: PairwiseSeparationId) -> EpistemicGraphPort:
        """Remove a pairwise separation record from the graph. Returns a new graph instance.

        Args:
            sid: The separation record ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the separation record.

        Raises:
            BrokenReferenceError: If the separation does not exist.
        """
        ...

    def remove_observation(self, oid: ObservationId) -> EpistemicGraphPort:
        """Remove an observation from the graph. Returns a new graph instance.

        Tears down ``Prediction.observations`` and ``Experiment.observations``
        backlinks. Observations are provenance records. Nothing hard-blocks
        their removal.

        Args:
            oid: The observation ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the observation.

        Raises:
            BrokenReferenceError: If the observation does not exist.
        """
        ...

    def remove_experiment(self, eid: ExperimentId) -> EpistemicGraphPort:
        """Remove an experiment from the graph. Returns a new graph instance.

        Clears ``Observation.experiment`` for all observations that
        referenced this experiment.

        Args:
            eid: The experiment ID to remove.

        Returns:
            EpistemicGraphPort: New graph without the experiment.

        Raises:
            BrokenReferenceError: If the experiment does not exist.
        """
        ...


class GraphRepository(Protocol):
    """Persistence abstraction for loading and saving the epistemic graph.

    Implementors provide storage-specific serialization/deserialization
    logic. The ``Gateway`` and ``EpistemeClient`` depend on this protocol
    rather than any specific storage format.

    Concrete implementations include:
    - ``JsonRepository``. A JSON file on the local filesystem.
    - Future: database-backed, remote API, etc.
    """

    def load(self) -> EpistemicGraphPort:
        """Deserialize and return the full epistemic graph from storage.

        Returns:
            EpistemicGraphPort: The fully hydrated epistemic graph.
        """
        ...

    def save(self, graph: EpistemicGraphPort) -> None:
        """Serialize and persist the epistemic graph, whatever is there now.

        Args:
            graph: The graph instance to persist.
        """
        ...

    def save_if_version(
        self, graph: EpistemicGraphPort, expected_version: int
    ) -> EpistemicGraphPort:
        """Persist the graph only if storage is still at the expected version.

        The check and the write must be a single atomic step. This is what
        keeps two sessions from overwriting each other's work.

        Args:
            graph: The graph instance to persist.
            expected_version: The version the graph was loaded at.

        Returns:
            EpistemicGraphPort: The graph as stored, with its new version.

        Raises:
            VersionConflictError: If storage is at a different version.
        """
        ...

    @property
    def supports_native_validation(self) -> bool:
        """Whether the backend can run domain validation natively.

        When ``True``, the gateway may skip the Python-side invariant
        check and delegate validation to the backend (e.g. a DB with
        constraint checks). Defaults to ``False``.

        Returns:
            bool: ``True`` if the backend performs native validation.
        """
        return False


class SnapshotStore(Protocol):
    """Storage for named copies of a graph, separate from the live one."""

    def save(self, label: str, graph: EpistemicGraphPort, *, overwrite: bool = False) -> None:
        """Store a graph under a label.

        Raises:
            FileExistsError: If the label is taken and ``overwrite`` is not set.
        """
        ...

    def load(self, label: str) -> EpistemicGraphPort:
        """Return the graph stored under a label.

        Raises:
            FileNotFoundError: If there is no such snapshot.
        """
        ...

    def labels(self) -> list[str]:
        """Return the labels of all snapshots, oldest first."""
        ...


__all__ = ["EpistemicGraphPort", "GraphRepository", "SnapshotStore"]
