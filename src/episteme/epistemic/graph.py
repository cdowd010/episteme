"""The EpistemicGraph: aggregate root for the epistemic domain.

External code NEVER modifies entities directly. It calls methods on the
graph, and the graph ensures consistency.

Every mutation method returns a NEW graph. This gives free undo/redo and
eliminates state corruption.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import copy
from dataclasses import dataclass, field, replace
from datetime import date
from enum import Enum
from typing import TYPE_CHECKING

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
from ._layers import Layer
from .codec import COLLECTIONS
from .evidence import (
    ADJUDICATED, current_grounds, has_evidence, parameter_snapshot, pin_evidence,
    prediction_terms,
)
from .links import CONDITIONED, RESTING_ON, forward_fields, ids, linkers
from .reviews import TARGETS, target_of, verdict_hash
from .errors import (
    BrokenReferenceError,
    CycleError,
    DuplicateIdError,
    EpistemicError,
    InvariantViolation,
)
from .types import (
    AcceptanceId,
    AnalysisId,
    AssumptionId,
    AssumptionSupportStatus,
    AssumptionStatus,
    ConfidenceTier,
    EvidenceKind,
    ExperimentId,
    ExperimentStatus,
    HypothesisId,
    HypothesisStatus,
    DeadEndId,
    DeadEndStatus,
    DiscoveryId,
    DiscoveryStatus,
    IndependenceGroupId,
    MeasurementRegime,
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
    ReviewId,
    ReviewStatus,
    PREDICTION_TRANSITIONS,
    HYPOTHESIS_TRANSITIONS,
    OBJECTIVE_TRANSITIONS,
    ASSUMPTION_TRANSITIONS,
    OBSERVATION_TRANSITIONS,
    DISCOVERY_TRANSITIONS,
    DEAD_END_TRANSITIONS,
    EXPERIMENT_TRANSITIONS,
    REVIEW_TRANSITIONS,
)


if TYPE_CHECKING:
    from .overview import Overview


@dataclass
class EpistemicGraph:
    """Complete epistemic state of a research project.

    The EpistemicGraph is the aggregate root for the epistemic domain.
    External code NEVER modifies entities directly. It calls methods
    on the graph, and the graph ensures consistency.

    Every mutation method returns a NEW graph instance. The old graph is
    left untouched, providing free rollback/undo semantics and
    eliminating state corruption from partial mutations.

    All bidirectional links between entities (e.g.
    ``Assumption.used_in_hypotheses`` ↔ ``Hypothesis.assumptions``,
    ``Parameter.used_in_analyses`` ↔ ``Analysis.uses_parameters``)
    are maintained automatically by the graph's register/update/remove
    methods.

    Attributes:
        hypotheses: Registry of all hypotheses, keyed by ``HypothesisId``.
        assumptions: Registry of all assumptions, keyed by ``AssumptionId``.
        predictions: Registry of all predictions, keyed by ``PredictionId``.
        objectives: Registry of all objectives, keyed by ``ObjectiveId``.
        discoveries: Registry of all discoveries, keyed by ``DiscoveryId``.
        analyses: Registry of all analyses, keyed by ``AnalysisId``.
        independence_groups: Registry of all independence groups, keyed
            by ``IndependenceGroupId``.
        pairwise_separations: Registry of all pairwise separation records,
            keyed by ``PairwiseSeparationId``.
        dead_ends: Registry of all dead end records, keyed by ``DeadEndId``.
        parameters: Registry of all parameters, keyed by ``ParameterId``.
        observations: Registry of all observations, keyed by ``ObservationId``.
        experiments: Registry of all experiments, keyed by ``ExperimentId``.
        acceptances: Registry of findings accepted as they are, keyed by
            ``AcceptanceId``.
        reviews: Registry of reviews and objections, keyed by ``ReviewId``.
        version: Monotonically increasing integer, incremented by the
            repository on each successful save. Zero for in-memory webs.
            Used for optimistic concurrency control when multiple sessions
            share the same backing store.
    """
    version: int = 0
    hypotheses: dict[HypothesisId, Hypothesis] = field(default_factory=dict)
    assumptions: dict[AssumptionId, Assumption] = field(default_factory=dict)
    predictions: dict[PredictionId, Prediction] = field(default_factory=dict)
    objectives: dict[ObjectiveId, Objective] = field(default_factory=dict)
    discoveries: dict[DiscoveryId, Discovery] = field(default_factory=dict)
    analyses: dict[AnalysisId, Analysis] = field(default_factory=dict)
    independence_groups: dict[IndependenceGroupId, IndependenceGroup] = field(
        default_factory=dict
    )
    pairwise_separations: dict[PairwiseSeparationId, PairwiseSeparation] = field(default_factory=dict)
    dead_ends: dict[DeadEndId, DeadEnd] = field(default_factory=dict)
    parameters: dict[ParameterId, Parameter] = field(default_factory=dict)
    observations: dict[ObservationId, Observation] = field(default_factory=dict)
    experiments: dict[ExperimentId, Experiment] = field(default_factory=dict)
    acceptances: dict[AcceptanceId, Acceptance] = field(default_factory=dict)
    reviews: dict[ReviewId, Review] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for resource, attr in COLLECTIONS.items():
            collection = getattr(self, attr)
            if not isinstance(collection, Layer):
                setattr(self, attr, Layer(resource, collection))
        self._last_sequence: int | None = None
        # The notes that storage keeps on the graph as it was read from there
        # (see ``overview.overview_of``). Each copy has them too.
        self.overview: Overview | None = None

    @property
    def last_sequence(self) -> int:
        """The latest place given out in the order of registration.

        Worked out once and then kept, through each copy. A repository that
        knows it sets it, which saves looking at everything.
        """
        if self._last_sequence is None:
            self._last_sequence = max((
                entity.sequence or 0
                for registry in (self.predictions, self.observations)
                for entity in registry.values()
            ), default=0)
        return self._last_sequence

    @last_sequence.setter
    def last_sequence(self, place: int) -> None:
        self._last_sequence = place

    # ── Links ─────────────────────────────────────────────────────

    def expect(self, records: Iterable[tuple[str, str]]) -> None:
        """Say which records are about to be read, so that storage can fetch them at once.

        Args:
            records: Resource and ID of each. They need not exist.
        """
        for resource, identifier in records:
            getattr(self, COLLECTIONS[resource]).expect(identifier)

    def referrers(self, resource: str, identifier: str) -> set[tuple[str, str, str]]:
        """Return the records that link to a record.

        Args:
            resource: The record's resource key, such as ``"hypothesis"``.
            identifier: The record's ID.

        Returns:
            set[tuple[str, str, str]]: ``(resource, ID, field)`` for each record
                whose ``field`` names this one. Backlinks, which the graph
                keeps, do not count; a verdict's ``evidence_refs`` do.
        """
        target = (resource, identifier)
        return {
            (owner, owner_id, name)
            for owner in linkers(resource)
            for owner_id, name in getattr(self, COLLECTIONS[owner]).referrers(target)
        }

    # ── Queries ───────────────────────────────────────────────────

    def get_hypothesis(self, cid: HypothesisId) -> Hypothesis | None:
        """Return a hypothesis by ID, or ``None`` when the hypothesis does not exist.

        Args:
            cid: The unique identifier of the hypothesis to look up.

        Returns:
            Hypothesis | None: The hypothesis instance, or ``None`` if not found.
        """
        return self.hypotheses.get(cid)

    def get_assumption(self, aid: AssumptionId) -> Assumption | None:
        """Return an assumption by ID, or ``None`` when absent from the graph.

        Args:
            aid: The unique identifier of the assumption to look up.

        Returns:
            Assumption | None: The assumption instance, or ``None`` if
                not found.
        """
        return self.assumptions.get(aid)

    def get_prediction(self, pid: PredictionId) -> Prediction | None:
        """Return a prediction by ID, or ``None`` when no match exists.

        Args:
            pid: The unique identifier of the prediction to look up.

        Returns:
            Prediction | None: The prediction instance, or ``None`` if
                not found.
        """
        return self.predictions.get(pid)

    def hypotheses_using_assumption(self, aid: AssumptionId) -> set[HypothesisId]:
        """Return all hypotheses that reference this assumption in their assumptions set.

        Performs a full scan of all hypotheses. The returned set contains only
        direct references, not transitive ones.

        Args:
            aid: The assumption ID to search for.

        Returns:
            set[HypothesisId]: IDs of all hypotheses whose ``assumptions`` field
                contains ``aid``.
        """
        return set(self._linking("assumption", aid, "hypothesis", "assumptions"))

    def hypothesis_lineage(self, cid: HypothesisId) -> set[HypothesisId]:
        """Compute the transitive closure of a hypothesis's ``depends_on`` chain.

        Returns all ancestor hypotheses reachable through the ``depends_on``
        DAG. The input hypothesis itself is NOT included in the result.
        Uses an iterative depth-first traversal.

        Args:
            cid: The hypothesis ID whose ancestors to compute.

        Returns:
            set[HypothesisId]: All ancestor hypothesis IDs (transitive ``depends_on``
                closure), excluding ``cid`` itself.
        """
        visited: set[HypothesisId] = set()
        stack = [cid]
        while stack:
            current = stack.pop()
            hypothesis = self.hypotheses.get(current)
            if hypothesis is None:
                continue
            for dep in hypothesis.depends_on:
                if dep not in visited:
                    visited.add(dep)
                    stack.append(dep)
        return visited

    def assumption_lineage(self, cid: HypothesisId) -> set[AssumptionId]:
        """Return all assumptions reachable through a hypothesis and its ancestors.

        Collects assumptions from the hypothesis and all its transitive
        ancestors (via ``depends_on``), then expands through assumption
        ``depends_on`` chains to capture presupposed assumptions.

        Args:
            cid: The hypothesis ID whose full assumption lineage to compute.

        Returns:
            set[AssumptionId]: All assumption IDs transitively reachable
                through hypothesis and assumption dependency chains.
        """
        all_hypotheses = self.hypothesis_lineage(cid) | {cid}
        direct: set[AssumptionId] = set()
        for ancestor_id in all_hypotheses:
            hypothesis = self.hypotheses.get(ancestor_id)
            if hypothesis:
                direct.update(hypothesis.assumptions)
        # Expand through assumption.depends_on chains
        result: set[AssumptionId] = set()
        stack = list(direct)
        while stack:
            aid = stack.pop()
            if aid in result:
                continue
            result.add(aid)
            assumption = self.assumptions.get(aid)
            if assumption:
                for dep in assumption.depends_on:
                    if dep not in result:
                        stack.append(dep)
        return result

    def prediction_implicit_assumptions(self, pid: PredictionId) -> set[AssumptionId]:
        """Return all assumptions in the full derivation chain of a prediction.

        Computes the complete set of assumptions the prediction silently
        rests on by combining:

        1. Assumptions from each hypothesis in ``hypothesis_ids`` and their ancestors
           (via ``assumption_lineage``).
        2. Assumptions presupposed by those assumptions (``depends_on``
           chains).
        3. Assumptions in ``conditional_on`` and their ``depends_on`` chains.

        Args:
            pid: The prediction ID whose implicit assumptions to compute.

        Returns:
            set[AssumptionId]: The complete set of assumption IDs the
                prediction depends on. Empty set if the prediction does
                not exist.
        """
        pred = self.predictions.get(pid)
        if pred is None:
            return set()
        result: set[AssumptionId] = set()
        for cid in pred.hypothesis_ids:
            result.update(self.assumption_lineage(cid))
        # Expand conditional_on through depends_on chains
        stack = list(pred.conditional_on)
        while stack:
            aid = stack.pop()
            if aid in result:
                continue
            result.add(aid)
            assumption = self.assumptions.get(aid)
            if assumption:
                for dep in assumption.depends_on:
                    if dep not in result:
                        stack.append(dep)
        return result

    def refutation_impact(self, pid: PredictionId) -> RefutationImpact:
        """Compute the blast radius when a prediction is refuted.

        Answers "what is called into question when this prediction fails?"
        Backward, that is what it was derived from, since one of these must be
        wrong. Forward, it is what else was derived from the same hypotheses.

        Args:
            pid: The prediction ID to analyze.

        Returns:
            RefutationImpact: Typed result with ``hypothesis_ids`` (direct
                hypotheses), ``hypothesis_ancestors`` (transitive ancestors
                excluding direct hypotheses), ``implicit_assumptions`` (full
                assumption chain), and ``dependent_hypotheses`` and
                ``dependent_predictions`` (what else rests on the direct
                hypotheses). All fields are empty sets if the prediction does
                not exist.
        """
        pred = self.predictions.get(pid)
        if pred is None:
            return RefutationImpact(
                hypothesis_ids=set(),
                hypothesis_ancestors=set(),
                implicit_assumptions=set(),
            )
        ancestors: set[HypothesisId] = set()
        hypotheses: set[HypothesisId] = set()
        predictions: set[PredictionId] = set()
        for cid in pred.hypothesis_ids:
            ancestors |= self.hypothesis_lineage(cid)
            hypotheses |= self.hypotheses_depending_on_hypothesis(cid)
            predictions |= self.predictions_depending_on_hypothesis(cid)
        return RefutationImpact(
            hypothesis_ids=pred.hypothesis_ids.copy(),
            hypothesis_ancestors=ancestors - pred.hypothesis_ids,
            implicit_assumptions=self.prediction_implicit_assumptions(pid),
            dependent_hypotheses=hypotheses - pred.hypothesis_ids,
            dependent_predictions=predictions - {pid},
        )

    def assumption_support_status(self, aid: AssumptionId) -> AssumptionSupportStatus:
        """Compute the full dependency and test coverage of an assumption.

        Answers "what depends on this assumption, and what tests it?"

        Args:
            aid: The assumption ID to analyze.

        Returns:
            AssumptionSupportStatus: Typed result with ``direct_hypotheses``
                (hypotheses referencing this assumption),
                ``dependent_predictions`` (predictions whose derivation chain
                includes this assumption), and ``tested_by`` (predictions that
                explicitly test it). All fields are empty sets if the
                assumption does not exist.
        """
        assumption = self.assumptions.get(aid)
        if assumption is None:
            return AssumptionSupportStatus(
                direct_hypotheses=set(),
                dependent_predictions=set(),
                tested_by=set(),
            )
        dependent = (
            ids(self, ("assumption", aid), RESTING_ON, "prediction")
            | ids(self, ("assumption", aid), CONDITIONED, "prediction")
        )
        return AssumptionSupportStatus(
            direct_hypotheses=assumption.used_in_hypotheses.copy(),
            dependent_predictions=dependent,
            tested_by=assumption.tested_by.copy(),
        )

    def hypotheses_depending_on_hypothesis(self, cid: HypothesisId) -> set[HypothesisId]:
        """Return all hypotheses that transitively depend on this hypothesis.

        Performs a forward traversal from ``cid`` using a reverse
        ``depends_on`` index: "if this hypothesis is wrong, which downstream
        hypotheses are built on it?" The input hypothesis itself is NOT included.

        Args:
            cid: The hypothesis ID to trace forward from.

        Returns:
            set[HypothesisId]: All downstream hypothesis IDs that directly or
                transitively depend on ``cid``.
        """
        return ids(self, ("hypothesis", cid), "~depends_on.~depends_on*", "hypothesis")

    def predictions_depending_on_hypothesis(self, cid: HypothesisId) -> set[PredictionId]:
        """Return all predictions whose derivation chain includes this hypothesis.

        Answers "if this hypothesis is retracted, which predictions are now
        suspect?" Considers both direct and downstream hypothesis dependencies.

        Args:
            cid: The hypothesis ID to trace forward from.

        Returns:
            set[PredictionId]: All prediction IDs whose ``hypothesis_ids``
                intersect with ``cid`` or any of its downstream dependents.
        """
        return ids(self, ("hypothesis", cid), "~depends_on*.~hypothesis_ids", "prediction")

    def parameter_impact(self, pid: ParameterId) -> ParameterImpact:
        """Compute the full blast radius of a parameter change.

        Walks the dependency chain: parameter → stale analyses → hypotheses
        covered by those analyses → predictions depending on those hypotheses.
        Also includes hypotheses with ``parameter_constraints`` annotations
        for this parameter and predictions directly linked to stale analyses.

        Args:
            pid: The parameter ID whose impact to compute.

        Returns:
            ParameterImpact: Typed result with ``stale_analyses``,
                ``constrained_hypotheses``, ``affected_hypotheses``, and
                ``affected_predictions``. All fields are empty sets if
                the parameter does not exist.
        """
        param = self.parameters.get(pid)
        if param is None:
            return ParameterImpact(
                stale_analyses=set(),
                constrained_hypotheses=set(),
                affected_hypotheses=set(),
                affected_predictions=set(),
            )
        stale_analyses = param.used_in_analyses.copy()
        # Claims covered by stale analyses
        affected_hypotheses: set[HypothesisId] = set()
        for anid in stale_analyses:
            analysis = self.analyses.get(anid)
            if analysis:
                affected_hypotheses.update(analysis.hypotheses_covered)
        # Claims with explicit threshold constraints on this parameter
        constrained_hypotheses = set(
            self._linking("parameter", pid, "hypothesis", "parameter_constraints")
        )
        affected_hypotheses.update(constrained_hypotheses)
        # Predictions depending on affected hypotheses (direct + downstream)
        affected_predictions: set[PredictionId] = set()
        for cid in affected_hypotheses:
            affected_predictions.update(self.predictions_depending_on_hypothesis(cid))
        # Also predictions directly linked to stale analyses
        for anid in stale_analyses:
            affected_predictions.update(self._linking("analysis", anid, "prediction", "analyses"))
        return ParameterImpact(
            stale_analyses=stale_analyses,
            constrained_hypotheses=constrained_hypotheses,
            affected_hypotheses=affected_hypotheses,
            affected_predictions=affected_predictions,
        )

    # ── Mutations (return new graph) ────────────────────────────────

    def register_hypothesis(self, hypothesis: Hypothesis) -> EpistemicGraph:
        """Register a new hypothesis in the graph.

        Enforces: no duplicate IDs, all referenced assumptions/hypotheses/analyses/
        parameters exist, no dependency cycles in ``depends_on``, and
        bidirectional backlinks are updated on assumptions and analyses.

        The incoming entity is deep-copied so the caller's reference cannot
        mutate the graph's stored copy after registration.

        Args:
            hypothesis: The hypothesis to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered hypothesis.

        Raises:
            DuplicateIdError: If ``hypothesis.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
            CycleError: If ``depends_on`` would create a dependency cycle.
        """
        if hypothesis.id in self.hypotheses:
            raise DuplicateIdError(f"Hypothesis {hypothesis.id} already exists")
        self._check_refs_exist(hypothesis.assumptions, self.assumptions, "assumption")
        self._check_refs_exist(hypothesis.depends_on, self.hypotheses, "hypothesis")
        self._check_refs_exist(hypothesis.analyses, self.analyses, "analysis")
        self._check_refs_exist(set(hypothesis.parameter_constraints.keys()), self.parameters, "parameter")
        self._check_refs_exist(hypothesis.objectives, self.objectives, "objective")
        self._check_refs_exist(hypothesis.observations, self.observations, "observation")
        self._check_no_cycle_with(hypothesis)

        new = self._copy()
        # Deep-copy the incoming entity so a caller who keeps a reference
        # cannot mutate the graph's stored copy after registration. All
        # register_* methods follow this same pattern.
        new.hypotheses[hypothesis.id] = copy.deepcopy(hypothesis)

        # Maintain bidirectional: assumption.used_in_hypotheses
        for aid in hypothesis.assumptions:
            new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
            new.assumptions[aid].used_in_hypotheses.add(hypothesis.id)

        # Maintain bidirectional: analysis.hypotheses_covered
        for anid in hypothesis.analyses:
            new.analyses[anid] = copy.deepcopy(new.analyses[anid])
            new.analyses[anid].hypotheses_covered.add(hypothesis.id)

        # Maintain bidirectional: objective.motivates_hypotheses
        for tid in hypothesis.objectives:
            new.objectives[tid] = copy.deepcopy(new.objectives[tid])
            new.objectives[tid].motivates_hypotheses.add(hypothesis.id)

        return new

    def register_assumption(self, assumption: Assumption) -> EpistemicGraph:
        """Register a new assumption in the graph.

        Validates that all ``depends_on`` references exist and that no
        cycle would be introduced. Backlinks ``used_in_hypotheses`` and
        ``tested_by`` are intentionally initialized to empty sets:
        they are owned by hypothesis and prediction operations respectively.

        Args:
            assumption: The assumption to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered assumption.

        Raises:
            DuplicateIdError: If ``assumption.id`` already exists.
            BrokenReferenceError: If any ``depends_on`` ID does not exist.
            CycleError: If ``depends_on`` would create a cycle.
        """
        if assumption.id in self.assumptions:
            raise DuplicateIdError(f"Assumption {assumption.id} already exists")
        self._check_refs_exist(assumption.depends_on, self.assumptions, "assumption")
        self._check_no_assumption_cycle_with(assumption)
        new = self._copy()
        stored = copy.deepcopy(assumption)
        stored.used_in_hypotheses = set()
        stored.tested_by = set()
        new.assumptions[assumption.id] = stored
        return new

    def register_prediction(self, prediction: Prediction) -> EpistemicGraph:
        """Register a new prediction in the graph.

        Validates that all referenced hypotheses, assumptions, analysis, and
        independence group exist. Updates bidirectional backlinks:
        ``Assumption.tested_by`` and ``IndependenceGroup.member_predictions``.
        ``observations`` is a backlink owned by observation operations and
        starts empty.

        If ``prediction.supersedes`` is set and the referenced prediction
        exists, the predecessor is automatically transitioned to
        ``SUPERSEDED`` (if the transition is allowed by the status table).

        Args:
            prediction: The prediction to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered prediction.

        Raises:
            DuplicateIdError: If ``prediction.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist,
                including ``supersedes``.
            InvariantViolation: If prediction fields are logically inconsistent
                (e.g. FULLY_SPECIFIED with free params, FIT_CHECK with
                NOVEL_PREDICTION, overlapping tests/conditional assumptions).
        """
        if prediction.id in self.predictions:
            raise DuplicateIdError(f"Prediction {prediction.id} already exists")
        self._check_refs_exist(prediction.hypothesis_ids, self.hypotheses, "hypothesis")
        self._check_refs_exist(prediction.tests_assumptions, self.assumptions, "assumption")
        self._check_refs_exist(prediction.conditional_on, self.assumptions, "assumption")
        self._check_refs_exist(prediction.analyses, self.analyses, "analysis")
        if prediction.independence_group:
            if prediction.independence_group not in self.independence_groups:
                raise BrokenReferenceError(
                    f"Independence group {prediction.independence_group} does not exist"
                )

        self._validate_prediction_consistency(prediction)

        if prediction.supersedes:
            if prediction.supersedes not in self.predictions:
                raise BrokenReferenceError(
                    f"Superseded prediction {prediction.supersedes} does not exist"
                )

        new = self._copy()
        stored = copy.deepcopy(prediction)
        stored.observations = set()   # backlink, owned by observation operations
        stored.withdrawn_observations = set()
        stored.sequence = new.last_sequence = self.last_sequence + 1
        stored.terms_at_evidence = None
        stored.grounds = {}
        self._note_grounds(stored)
        stored.adjudication_rationale = pin_evidence(self, stored.adjudication_rationale)
        new.predictions[prediction.id] = stored

        # Maintain bidirectional: assumption.tested_by
        for aid in prediction.tests_assumptions:
            new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
            new.assumptions[aid].tested_by.add(prediction.id)

        # Maintain bidirectional: group.member_predictions
        if prediction.independence_group:
            gid = prediction.independence_group
            new.independence_groups[gid] = copy.deepcopy(new.independence_groups[gid])
            new.independence_groups[gid].member_predictions.add(prediction.id)

        if prediction.supersedes:
            new._mark_superseded(prediction.supersedes)

        return new

    def register_analysis(self, analysis: Analysis) -> EpistemicGraph:
        """Register a new analysis reference in the graph.

        Validates that all ``uses_parameters`` IDs exist and updates the
        bidirectional ``Parameter.used_in_analyses`` backlink.
        ``hypotheses_covered`` is a backlink owned by hypothesis operations and
        starts empty.

        Args:
            analysis: The analysis to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered analysis.

        Raises:
            DuplicateIdError: If ``analysis.id`` already exists.
            BrokenReferenceError: If any ``uses_parameters`` ID does not exist.
        """
        if analysis.id in self.analyses:
            raise DuplicateIdError(f"Analysis {analysis.id} already exists")
        self._check_refs_exist(analysis.uses_parameters, self.parameters, "parameter")

        new = self._copy()
        stored = copy.deepcopy(analysis)
        stored.hypotheses_covered = set()
        stored.last_result_parameters = (
            parameter_snapshot(self, stored) if stored.last_result is not None else {}
        )
        new.analyses[analysis.id] = stored

        # Maintain bidirectional: parameter.used_in_analyses
        for pid in analysis.uses_parameters:
            new.parameters[pid] = copy.deepcopy(new.parameters[pid])
            new.parameters[pid].used_in_analyses.add(analysis.id)

        return new

    def register_objective(self, objective: Objective) -> EpistemicGraph:
        """Register a new objective in the graph.

        Validates that all ``related_predictions``, ``related_dead_ends``,
        and ``related_discoveries`` IDs exist.
        ``motivates_hypotheses`` is a backlink maintained by hypothesis
        operations and starts empty.

        Args:
            objective: The objective to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered objective.

        Raises:
            DuplicateIdError: If ``objective.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        if objective.id in self.objectives:
            raise DuplicateIdError(f"Objective {objective.id} already exists")
        self._check_refs_exist(objective.related_predictions, self.predictions, "prediction")
        self._check_refs_exist(objective.related_dead_ends, self.dead_ends, "dead_end")
        self._check_refs_exist(objective.related_discoveries, self.discoveries, "discovery")
        self._check_refs_exist(objective.related_observations, self.observations, "observation")
        new = self._copy()
        stored = copy.deepcopy(objective)
        stored.motivates_hypotheses = set()
        new.objectives[objective.id] = stored
        return new

    def register_independence_group(self, group: IndependenceGroup) -> EpistemicGraph:
        """Register a new independence group in the graph.

        Validates that all ``hypothesis_lineage`` and ``assumption_lineage`` IDs
        exist. ``member_predictions`` is a backlink owned by prediction
        operations and starts empty.

        Args:
            group: The independence group to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered group.

        Raises:
            DuplicateIdError: If ``group.id`` already exists.
            BrokenReferenceError: If any lineage ID does not exist.
        """
        if group.id in self.independence_groups:
            raise DuplicateIdError(f"Independence group {group.id} already exists")
        self._check_refs_exist(group.hypothesis_lineage, self.hypotheses, "hypothesis")
        self._check_refs_exist(group.assumption_lineage, self.assumptions, "assumption")
        new = self._copy()
        stored = copy.deepcopy(group)
        stored.member_predictions = set()
        new.independence_groups[group.id] = stored
        return new

    def register_discovery(self, discovery: Discovery) -> EpistemicGraph:
        """Register a new discovery in the graph.

        Validates that all ``related_hypotheses`` and ``related_predictions``
        IDs exist.

        Args:
            discovery: The discovery to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered discovery.

        Raises:
            DuplicateIdError: If ``discovery.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        if discovery.id in self.discoveries:
            raise DuplicateIdError(f"Discovery {discovery.id} already exists")
        self._check_refs_exist(discovery.related_hypotheses, self.hypotheses, "hypothesis")
        self._check_refs_exist(discovery.related_predictions, self.predictions, "prediction")
        new = self._copy()
        new.discoveries[discovery.id] = copy.deepcopy(discovery)
        return new

    def register_dead_end(self, dead_end: DeadEnd) -> EpistemicGraph:
        """Register a new dead end record in the graph.

        Validates that all ``related_hypotheses`` and ``related_predictions``
        IDs exist.

        Args:
            dead_end: The dead end to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered dead end.

        Raises:
            DuplicateIdError: If ``dead_end.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        if dead_end.id in self.dead_ends:
            raise DuplicateIdError(f"DeadEnd {dead_end.id} already exists")
        self._check_refs_exist(dead_end.related_hypotheses, self.hypotheses, "hypothesis")
        self._check_refs_exist(dead_end.related_predictions, self.predictions, "prediction")
        new = self._copy()
        new.dead_ends[dead_end.id] = copy.deepcopy(dead_end)
        return new

    def register_parameter(self, parameter: Parameter) -> EpistemicGraph:
        """Register a new parameter constant in the graph.

        ``used_in_analyses`` is a backlink owned by analysis operations
        and starts empty.

        Args:
            parameter: The parameter to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered parameter.

        Raises:
            DuplicateIdError: If ``parameter.id`` already exists.
        """
        if parameter.id in self.parameters:
            raise DuplicateIdError(f"Parameter {parameter.id} already exists")
        new = self._copy()
        stored = copy.deepcopy(parameter)
        stored.used_in_analyses = set()
        new.parameters[parameter.id] = stored
        return new

    def add_pairwise_separation(self, sep: PairwiseSeparation) -> EpistemicGraph:
        """Register a pairwise separation record between two independence groups.

        Documents why two independence groups provide genuinely separate
        evidence. Both groups must already exist and must be distinct.

        Args:
            sep: The separation record to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered separation.

        Raises:
            DuplicateIdError: If ``sep.id`` already exists.
            BrokenReferenceError: If either group does not exist or both
                groups are the same.
        """
        if sep.id in self.pairwise_separations:
            raise DuplicateIdError(f"PairwiseSeparation {sep.id} already exists")
        self._check_separation(sep)
        new = self._copy()
        new.pairwise_separations[sep.id] = copy.deepcopy(sep)
        return new

    def register_acceptance(self, acceptance: Acceptance) -> EpistemicGraph:
        """Record that a finding is accepted as it is.

        Args:
            acceptance: The record. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the acceptance.

        Raises:
            DuplicateIdError: If ``acceptance.id`` already exists.
        """
        if acceptance.id in self.acceptances:
            raise DuplicateIdError(f"Acceptance {acceptance.id} already exists")
        new = self._copy()
        new.acceptances[acceptance.id] = copy.deepcopy(acceptance)
        return new

    def update_acceptance(self, new_acceptance: Acceptance) -> EpistemicGraph:
        """Replace an acceptance's fields.

        Args:
            new_acceptance: The updated record. Must have the same ``id`` as
                an existing one.

        Returns:
            EpistemicGraph: A new graph instance with the updated acceptance.

        Raises:
            BrokenReferenceError: If the acceptance does not exist.
        """
        if new_acceptance.id not in self.acceptances:
            raise BrokenReferenceError(f"Acceptance {new_acceptance.id} does not exist")
        new = self._copy()
        new.acceptances[new_acceptance.id] = copy.deepcopy(new_acceptance)
        return new

    def remove_acceptance(self, acid: AcceptanceId) -> EpistemicGraph:
        """Remove an acceptance, so that the finding is open again.

        Args:
            acid: The acceptance ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the acceptance.

        Raises:
            BrokenReferenceError: If the acceptance does not exist.
        """
        if acid not in self.acceptances:
            raise BrokenReferenceError(f"Acceptance {acid} does not exist")
        new = self._copy()
        del new.acceptances[acid]
        return new

    def register_review(self, review: Review) -> EpistemicGraph:
        """Record what someone makes of a verdict, or their objection to something else.

        Args:
            review: The record. Must have a unique ``id``, and name what it is
                about in one of the fields in ``TARGETS``.

        Returns:
            EpistemicGraph: A new graph instance containing the review, along
                with the verdict it is of.

        Raises:
            DuplicateIdError: If ``review.id`` already exists.
            BrokenReferenceError: If what it is about does not exist.
            InvariantViolation: If it is about nothing or several things, about
                a prediction without a verdict, agrees with something other
                than a verdict or says what was found for it, or objects
                without saying why.
        """
        if review.id in self.reviews:
            raise DuplicateIdError(f"Review {review.id} already exists")
        about = [name for name in TARGETS if getattr(review, name) is not None]
        if len(about) != 1:
            raise InvariantViolation(
                f"Review {review.id} has to name what it is about: one of {', '.join(TARGETS)}"
            )
        resource, identifier = target_of(review)
        self._check_refs_exist({identifier}, getattr(self, COLLECTIONS[resource]), resource)
        if not review.agrees and not (review.note or "").strip():
            raise InvariantViolation("Say why you disagree: give a note")
        stored = copy.deepcopy(review)
        if resource == "prediction":
            prediction = self.predictions[identifier]
            if prediction.status not in ADJUDICATED:
                raise InvariantViolation(
                    f"{identifier} has no verdict to review: it is {prediction.status.value}"
                )
            stored.verdict = verdict_hash(prediction)
            stored.verdict_status = prediction.status.value
        elif review.agrees:
            raise InvariantViolation(
                f"{identifier} can only be objected to: agreeing with it is no evidence for it"
            )
        elif review.found is not None:
            raise InvariantViolation(
                f"'found' is a value to compare with a verdict, and {identifier} has none: "
                f"say it in the note"
            )
        new = self._copy()
        new.reviews[review.id] = stored
        return new

    def update_review(self, new_review: Review) -> EpistemicGraph:
        """Replace a review's note, status or reply.

        Args:
            new_review: The updated record. Must have the same ``id`` as an
                existing one, and be about the same thing.

        Returns:
            EpistemicGraph: A new graph instance with the updated review.

        Raises:
            BrokenReferenceError: If the review does not exist.
            InvariantViolation: If it would be about something else, or the
                transition is not allowed.
        """
        if new_review.id not in self.reviews:
            raise BrokenReferenceError(f"Review {new_review.id} does not exist")
        old = self.reviews[new_review.id]
        self._check_status_change(old, new_review, REVIEW_TRANSITIONS, "review")
        fixed = (*TARGETS, "agrees")
        if any(getattr(old, name) != getattr(new_review, name) for name in fixed):
            raise InvariantViolation(
                f"What review {old.id} is about, and whether it agrees, cannot be changed: "
                f"give a new review"
            )
        new = self._copy()
        new.reviews[old.id] = replace(
            new_review, verdict=old.verdict, verdict_status=old.verdict_status,
        )
        return new

    def transition_review(self, rid: ReviewId, new_status: ReviewStatus) -> EpistemicGraph:
        """Withdraw a review.

        Args:
            rid: The review ID to transition.
            new_status: The new status to assign.

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the review does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if rid not in self.reviews:
            raise BrokenReferenceError(f"Review {rid} does not exist")
        return self.update_review(replace(self.reviews[rid], status=new_status))

    def remove_review(self, rid: ReviewId) -> EpistemicGraph:
        """Remove a review.

        Args:
            rid: The review ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the review.

        Raises:
            BrokenReferenceError: If the review does not exist.
        """
        if rid not in self.reviews:
            raise BrokenReferenceError(f"Review {rid} does not exist")
        new = self._copy()
        del new.reviews[rid]
        return new

    def transition_prediction(
        self, pid: PredictionId, new_status: PredictionStatus
    ) -> EpistemicGraph:
        """Change a prediction's lifecycle status.

        Args:
            pid: The prediction ID to transition.
            new_status: The new status to assign.

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the prediction does not exist.
            InvariantViolation: If the transition is not allowed, or if
                transitioning to an adjudicated status without the
                required observed evidence.
        """
        if pid not in self.predictions:
            raise BrokenReferenceError(f"Prediction {pid} does not exist")

        pred = self.predictions[pid]
        self._check_transition(
            pred.status, new_status, PREDICTION_TRANSITIONS, "prediction", pid
        )
        self._check_evidence_recorded(pred, new_status)

        new = self._copy()
        new.predictions[pid] = copy.deepcopy(new.predictions[pid])
        new.predictions[pid].status = new_status
        new._note_grounds(new.predictions[pid])
        return new

    def transition_dead_end(
        self,
        did: DeadEndId,
        new_status: DeadEndStatus,
    ) -> EpistemicGraph:
        """Change a dead end's lifecycle status.

        Args:
            did: The dead end ID to transition.
            new_status: The new status to assign (ACTIVE, RESOLVED, or ARCHIVED).

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the dead end does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if did not in self.dead_ends:
            raise BrokenReferenceError(f"DeadEnd {did} does not exist")
        self._check_transition(
            self.dead_ends[did].status, new_status,
            DEAD_END_TRANSITIONS, "dead_end", did,
        )
        new = self._copy()
        new.dead_ends[did] = copy.deepcopy(new.dead_ends[did])
        new.dead_ends[did].status = new_status
        return new

    def transition_hypothesis(self, cid: HypothesisId, new_status: HypothesisStatus) -> EpistemicGraph:
        """Change a hypothesis's lifecycle status.

        Args:
            cid: The hypothesis ID to transition.
            new_status: The new status (ACTIVE, REVISED, RETRACTED, or DEFERRED).

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the hypothesis does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if cid not in self.hypotheses:
            raise BrokenReferenceError(f"Hypothesis {cid} does not exist")
        self._check_transition(
            self.hypotheses[cid].status, new_status,
            HYPOTHESIS_TRANSITIONS, "hypothesis", cid,
        )
        new = self._copy()
        new.hypotheses[cid] = copy.deepcopy(new.hypotheses[cid])
        new.hypotheses[cid].status = new_status
        return new

    def transition_objective(self, tid: ObjectiveId, new_status: ObjectiveStatus) -> EpistemicGraph:
        """Change an objective's lifecycle status.

        Args:
            tid: The objective ID to transition.
            new_status: The new status.

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the objective does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if tid not in self.objectives:
            raise BrokenReferenceError(f"Objective {tid} does not exist")
        self._check_transition(
            self.objectives[tid].status, new_status,
            OBJECTIVE_TRANSITIONS, "objective", tid,
        )
        new = self._copy()
        new.objectives[tid] = copy.deepcopy(new.objectives[tid])
        new.objectives[tid].status = new_status
        return new

    def transition_assumption(
        self, aid: AssumptionId, new_status: AssumptionStatus
    ) -> EpistemicGraph:
        """Change an assumption's lifecycle status.

        Args:
            aid: The assumption ID to transition.
            new_status: The new status (ACTIVE, QUESTIONED, FALSIFIED,
                or RETIRED).

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the assumption does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if aid not in self.assumptions:
            raise BrokenReferenceError(f"Assumption {aid} does not exist")
        self._check_transition(
            self.assumptions[aid].status, new_status,
            ASSUMPTION_TRANSITIONS, "assumption", aid,
        )
        new = self._copy()
        new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
        new.assumptions[aid].status = new_status
        return new

    def transition_discovery(self, did: DiscoveryId, new_status: DiscoveryStatus) -> EpistemicGraph:
        """Change a discovery's lifecycle status.

        Args:
            did: The discovery ID to transition.
            new_status: The new status (NEW, INTEGRATED, or ARCHIVED).

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the discovery does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if did not in self.discoveries:
            raise BrokenReferenceError(f"Discovery {did} does not exist")
        self._check_transition(
            self.discoveries[did].status, new_status,
            DISCOVERY_TRANSITIONS, "discovery", did,
        )
        new = self._copy()
        new.discoveries[did] = copy.deepcopy(new.discoveries[did])
        new.discoveries[did].status = new_status
        return new

    def record_analysis_result(
        self,
        anid: AnalysisId,
        result: object,
        *,
        git_sha: str | None = None,
        result_date: date | None = None,
        parameters: Mapping[ParameterId, object] | None = None,
    ) -> EpistemicGraph:
        """Record the output of a completed analysis run.

        Sets ``last_result``, ``last_result_sha``, and ``last_result_date``
        on the analysis while preserving every other field (path, command,
        uses_parameters, hypotheses_covered) exactly as-is. Also records the
        current values of the parameters it uses, which is what staleness
        is later judged against.

        This is intentionally a narrow mutation. The researcher records
        what came out of running the analysis without touching any of the
        provenance or structural metadata.

        Args:
            anid: The analysis ID to record a result for.
            result: The output value of the analysis run.
            git_sha: Optional git SHA of the analysis code at run time.
            result_date: Optional date when the result was recorded.
            parameters: State of the parameters it was computed with, as kept
                in ``last_result_parameters``. Defaults to their current one.

        Returns:
            EpistemicGraph: A new graph instance with the analysis result recorded.

        Raises:
            BrokenReferenceError: If the analysis does not exist.
        """
        if anid not in self.analyses:
            raise BrokenReferenceError(f"Analysis {anid} does not exist")
        new = self._copy()
        analysis = copy.deepcopy(new.analyses[anid])
        analysis.last_result = copy.deepcopy(result)
        analysis.last_result_sha = git_sha
        analysis.last_result_date = result_date
        analysis.last_result_parameters = (
            parameter_snapshot(self, analysis) if parameters is None else dict(parameters)
        )
        new.analyses[anid] = analysis
        return new

    # ── Update mutations: re-links bidirectional relationships ───

    def update_hypothesis(self, new_hypothesis: Hypothesis) -> EpistemicGraph:
        """Replace a hypothesis's fields while maintaining all bidirectional links.

        The new hypothesis must have the same ID as an existing hypothesis. Diffs
        old vs new link sets for assumptions and analyses, removing stale
        backlinks and adding new ones. Validates new refs exist and that
        no dependency cycle is introduced.

        Args:
            new_hypothesis: The updated hypothesis. Must have the same ``id`` as
                an existing hypothesis in the graph.

        Returns:
            EpistemicGraph: A new graph instance with the updated hypothesis and
                corrected bidirectional links.

        Raises:
            BrokenReferenceError: If the hypothesis does not exist or if any
                newly referenced ID does not exist.
            CycleError: If the updated ``depends_on`` would create a cycle.
        """
        if new_hypothesis.id not in self.hypotheses:
            raise BrokenReferenceError(f"Hypothesis {new_hypothesis.id} does not exist")
        self._check_status_change(self.hypotheses[new_hypothesis.id], new_hypothesis, HYPOTHESIS_TRANSITIONS, "hypothesis")
        old = self.hypotheses[new_hypothesis.id]
        self._check_refs_exist(new_hypothesis.assumptions, self.assumptions, "assumption")
        self._check_refs_exist(new_hypothesis.depends_on, self.hypotheses, "hypothesis")
        self._check_refs_exist(new_hypothesis.analyses, self.analyses, "analysis")
        self._check_refs_exist(set(new_hypothesis.parameter_constraints.keys()), self.parameters, "parameter")
        self._check_refs_exist(new_hypothesis.objectives, self.objectives, "objective")
        self._check_refs_exist(new_hypothesis.observations, self.observations, "observation")
        self._check_no_cycle_with(new_hypothesis)

        new = self._copy()
        new.hypotheses[new_hypothesis.id] = copy.deepcopy(new_hypothesis)

        # Diff assumption.used_in_hypotheses
        for aid in old.assumptions - new_hypothesis.assumptions:
            new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
            new.assumptions[aid].used_in_hypotheses.discard(new_hypothesis.id)
        for aid in new_hypothesis.assumptions - old.assumptions:
            new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
            new.assumptions[aid].used_in_hypotheses.add(new_hypothesis.id)

        # Diff analysis.hypotheses_covered
        for anid in old.analyses - new_hypothesis.analyses:
            new.analyses[anid] = copy.deepcopy(new.analyses[anid])
            new.analyses[anid].hypotheses_covered.discard(new_hypothesis.id)
        for anid in new_hypothesis.analyses - old.analyses:
            new.analyses[anid] = copy.deepcopy(new.analyses[anid])
            new.analyses[anid].hypotheses_covered.add(new_hypothesis.id)

        # Diff objective.motivates_hypotheses
        for tid in old.objectives - new_hypothesis.objectives:
            new.objectives[tid] = copy.deepcopy(new.objectives[tid])
            new.objectives[tid].motivates_hypotheses.discard(new_hypothesis.id)
        for tid in new_hypothesis.objectives - old.objectives:
            new.objectives[tid] = copy.deepcopy(new.objectives[tid])
            new.objectives[tid].motivates_hypotheses.add(new_hypothesis.id)

        return new

    def update_assumption(self, new_assumption: Assumption) -> EpistemicGraph:
        """Replace an assumption's fields, preserving owned backlinks.

        ``used_in_hypotheses`` and ``tested_by`` are maintained by hypothesis and
        prediction operations respectively. They are preserved from the
        old assumption. Only ``depends_on`` chain changes need validation.

        Args:
            new_assumption: The updated assumption. Must have the same ``id``
                as an existing assumption.

        Returns:
            EpistemicGraph: A new graph instance with the updated assumption.

        Raises:
            BrokenReferenceError: If the assumption does not exist or if
                any ``depends_on`` ID does not exist.
            CycleError: If the updated ``depends_on`` would create a cycle.
        """
        if new_assumption.id not in self.assumptions:
            raise BrokenReferenceError(f"Assumption {new_assumption.id} does not exist")
        self._check_status_change(self.assumptions[new_assumption.id], new_assumption, ASSUMPTION_TRANSITIONS, "assumption")
        old = self.assumptions[new_assumption.id]
        self._check_refs_exist(new_assumption.depends_on, self.assumptions, "assumption")
        self._check_no_assumption_cycle_with(new_assumption)

        new = self._copy()
        # Preserve backlinks that are owned by other entities
        updated = copy.deepcopy(new_assumption)
        updated.used_in_hypotheses = copy.deepcopy(old.used_in_hypotheses)
        updated.tested_by = copy.deepcopy(old.tested_by)
        new.assumptions[new_assumption.id] = updated
        return new

    def update_prediction(self, new_prediction: Prediction) -> EpistemicGraph:
        """Replace a prediction's fields while maintaining all bidirectional links.

        Diffs old vs new ``tests_assumptions`` and ``independence_group``
        sets, updating backlinks on assumptions and independence groups
        accordingly. ``observations`` is owned by observation operations and
        is preserved. A newly set ``supersedes`` transitions the predecessor,
        exactly as it does at registration.

        Args:
            new_prediction: The updated prediction. Must have the same ``id``
                as an existing prediction.

        Returns:
            EpistemicGraph: A new graph instance with the updated prediction and
                corrected bidirectional links.

        Raises:
            BrokenReferenceError: If the prediction does not exist or if
                any newly referenced ID does not exist.
            InvariantViolation: If prediction fields are logically inconsistent
                (e.g. FULLY_SPECIFIED with free params, FIT_CHECK with
                NOVEL_PREDICTION, overlapping tests/conditional assumptions).
        """
        if new_prediction.id not in self.predictions:
            raise BrokenReferenceError(f"Prediction {new_prediction.id} does not exist")
        self._check_status_change(self.predictions[new_prediction.id], new_prediction, PREDICTION_TRANSITIONS, "prediction")
        old = self.predictions[new_prediction.id]
        self._check_refs_exist(new_prediction.hypothesis_ids, self.hypotheses, "hypothesis")
        self._check_refs_exist(new_prediction.tests_assumptions, self.assumptions, "assumption")
        self._check_refs_exist(new_prediction.conditional_on, self.assumptions, "assumption")
        self._check_refs_exist(new_prediction.analyses, self.analyses, "analysis")
        if new_prediction.independence_group and new_prediction.independence_group not in self.independence_groups:
            raise BrokenReferenceError(f"Independence group {new_prediction.independence_group} does not exist")

        self._validate_prediction_consistency(new_prediction)
        if new_prediction.supersedes and new_prediction.supersedes not in self.predictions:
            raise BrokenReferenceError(
                f"Superseded prediction {new_prediction.supersedes} does not exist"
            )
        if new_prediction.status != old.status:
            self._check_evidence_recorded(new_prediction, new_prediction.status)

        new = self._copy()
        updated = copy.deepcopy(new_prediction)
        updated.observations = old.observations.copy()   # preserve backlink
        updated.withdrawn_observations = old.withdrawn_observations.copy()
        updated.sequence = old.sequence
        # Evidence that arrives together with a rewording is measured against
        # the wording before it.
        updated.terms_at_evidence = old.terms_at_evidence
        if updated.terms_at_evidence is None and (has_evidence(old) or has_evidence(updated)):
            updated.terms_at_evidence = prediction_terms(old)
        updated.grounds = dict(old.grounds)
        self._note_grounds(updated)
        if updated.adjudication_rationale != old.adjudication_rationale:
            updated.adjudication_rationale = pin_evidence(self, updated.adjudication_rationale)
        new.predictions[new_prediction.id] = updated

        # Diff assumption.tested_by
        for aid in old.tests_assumptions - new_prediction.tests_assumptions:
            new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
            new.assumptions[aid].tested_by.discard(new_prediction.id)
        for aid in new_prediction.tests_assumptions - old.tests_assumptions:
            new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
            new.assumptions[aid].tested_by.add(new_prediction.id)

        # Diff independence_group.member_predictions
        if old.independence_group != new_prediction.independence_group:
            if old.independence_group and old.independence_group in new.independence_groups:
                old_gid = old.independence_group
                new.independence_groups[old_gid] = copy.deepcopy(new.independence_groups[old_gid])
                new.independence_groups[old_gid].member_predictions.discard(new_prediction.id)
            if new_prediction.independence_group and new_prediction.independence_group in new.independence_groups:
                new_gid = new_prediction.independence_group
                new.independence_groups[new_gid] = copy.deepcopy(new.independence_groups[new_gid])
                new.independence_groups[new_gid].member_predictions.add(new_prediction.id)

        if new_prediction.supersedes and new_prediction.supersedes != old.supersedes:
            new._mark_superseded(new_prediction.supersedes)

        return new

    def update_parameter(self, new_parameter: Parameter) -> EpistemicGraph:
        """Replace a parameter's fields (value, unit, uncertainty, etc.).

        ``used_in_analyses`` is a backlink maintained by analysis operations;
        it is preserved from the old parameter so callers cannot
        accidentally corrupt the staleness tracking index.

        Args:
            new_parameter: The updated parameter. Must have the same ``id``
                as an existing parameter.

        Returns:
            EpistemicGraph: A new graph instance with the updated parameter.

        Raises:
            BrokenReferenceError: If the parameter does not exist.
        """
        if new_parameter.id not in self.parameters:
            raise BrokenReferenceError(f"Parameter {new_parameter.id} does not exist")
        old = self.parameters[new_parameter.id]
        new = self._copy()
        updated = copy.deepcopy(new_parameter)
        updated.used_in_analyses = copy.deepcopy(old.used_in_analyses)
        new.parameters[new_parameter.id] = updated
        return new

    def update_analysis(self, new_analysis: Analysis) -> EpistemicGraph:
        """Replace an analysis's fields while maintaining bidirectional links.

        ``hypotheses_covered`` is a backlink maintained by hypothesis operations and
        is preserved as-is. Diffs ``uses_parameters`` and updates
        ``Parameter.used_in_analyses`` accordingly.

        Args:
            new_analysis: The updated analysis. Must have the same ``id``
                as an existing analysis.

        Returns:
            EpistemicGraph: A new graph instance with the updated analysis and
                corrected parameter backlinks.

        Raises:
            BrokenReferenceError: If the analysis does not exist or if
                any ``uses_parameters`` ID does not exist.
        """
        if new_analysis.id not in self.analyses:
            raise BrokenReferenceError(f"Analysis {new_analysis.id} does not exist")
        old = self.analyses[new_analysis.id]
        self._check_refs_exist(new_analysis.uses_parameters, self.parameters, "parameter")

        new = self._copy()
        updated = copy.deepcopy(new_analysis)
        # Preserve backlink owned by hypothesis operations
        updated.hypotheses_covered = copy.deepcopy(old.hypotheses_covered)
        result_changed = (
            (updated.last_result, updated.last_result_sha, updated.last_result_date)
            != (old.last_result, old.last_result_sha, old.last_result_date)
        )
        if result_changed:
            updated.last_result_parameters = (
                parameter_snapshot(self, updated) if updated.last_result is not None else {}
            )
        else:
            updated.last_result_parameters = copy.deepcopy(old.last_result_parameters)
        new.analyses[new_analysis.id] = updated

        # Diff parameter.used_in_analyses
        for pid in old.uses_parameters - new_analysis.uses_parameters:
            if pid in new.parameters:
                new.parameters[pid] = copy.deepcopy(new.parameters[pid])
                new.parameters[pid].used_in_analyses.discard(new_analysis.id)
        for pid in new_analysis.uses_parameters - old.uses_parameters:
            new.parameters[pid] = copy.deepcopy(new.parameters[pid])
            new.parameters[pid].used_in_analyses.add(new_analysis.id)

        return new

    def update_objective(self, new_objective: Objective) -> EpistemicGraph:
        """Replace an objective's fields.

        Validates that all ``related_predictions``, ``related_dead_ends``,
        ``related_discoveries``, and ``related_observations`` IDs exist.
        ``motivates_hypotheses`` is a backlink maintained by hypothesis operations
        and is preserved from the existing objective.

        Args:
            new_objective: The updated objective. Must have the same ``id``
                as an existing objective.

        Returns:
            EpistemicGraph: A new graph instance with the updated objective.

        Raises:
            BrokenReferenceError: If the objective does not exist or if
                any referenced ID does not exist.
        """
        if new_objective.id not in self.objectives:
            raise BrokenReferenceError(f"Objective {new_objective.id} does not exist")
        self._check_status_change(self.objectives[new_objective.id], new_objective, OBJECTIVE_TRANSITIONS, "objective")
        old = self.objectives[new_objective.id]
        self._check_refs_exist(new_objective.related_predictions, self.predictions, "prediction")
        self._check_refs_exist(new_objective.related_dead_ends, self.dead_ends, "dead_end")
        self._check_refs_exist(new_objective.related_discoveries, self.discoveries, "discovery")
        self._check_refs_exist(new_objective.related_observations, self.observations, "observation")
        new = self._copy()
        updated = copy.deepcopy(new_objective)
        updated.motivates_hypotheses = copy.deepcopy(old.motivates_hypotheses)
        new.objectives[new_objective.id] = updated
        return new

    def update_independence_group(self, new_group: IndependenceGroup) -> EpistemicGraph:
        """Replace an independence group's annotation fields.

        ``member_predictions`` is a backlink maintained by prediction
        operations. Preserved from the existing group. Validates
        ``hypothesis_lineage`` and ``assumption_lineage`` refs.

        Args:
            new_group: The updated independence group. Must have the same
                ``id`` as an existing group.

        Returns:
            EpistemicGraph: A new graph instance with the updated group.

        Raises:
            BrokenReferenceError: If the group does not exist or if
                any lineage ID does not exist.
        """
        if new_group.id not in self.independence_groups:
            raise BrokenReferenceError(f"IndependenceGroup {new_group.id} does not exist")
        old = self.independence_groups[new_group.id]
        self._check_refs_exist(new_group.hypothesis_lineage, self.hypotheses, "hypothesis")
        self._check_refs_exist(new_group.assumption_lineage, self.assumptions, "assumption")

        new = self._copy()
        updated = copy.deepcopy(new_group)
        updated.member_predictions = copy.deepcopy(old.member_predictions)
        new.independence_groups[new_group.id] = updated
        return new

    def update_pairwise_separation(self, new_sep: PairwiseSeparation) -> EpistemicGraph:
        """Replace a pairwise separation record's fields.

        Validates that both referenced groups still exist and are distinct.

        Args:
            new_sep: The updated separation record. Must have the same ``id``
                as an existing record.

        Returns:
            EpistemicGraph: A new graph instance with the updated separation.

        Raises:
            BrokenReferenceError: If the separation does not exist, if either
                group does not exist, or if both groups are the same.
        """
        if new_sep.id not in self.pairwise_separations:
            raise BrokenReferenceError(f"PairwiseSeparation {new_sep.id} does not exist")
        self._check_separation(new_sep)
        new = self._copy()
        new.pairwise_separations[new_sep.id] = copy.deepcopy(new_sep)
        return new

    def update_discovery(self, new_discovery: Discovery) -> EpistemicGraph:
        """Replace a discovery's fields.

        Validates that all ``related_hypotheses`` and ``related_predictions``
        IDs exist.

        Args:
            new_discovery: The updated discovery. Must have the same ``id``
                as an existing discovery.

        Returns:
            EpistemicGraph: A new graph instance with the updated discovery.

        Raises:
            BrokenReferenceError: If the discovery does not exist or if
                any referenced ID does not exist.
        """
        if new_discovery.id not in self.discoveries:
            raise BrokenReferenceError(f"Discovery {new_discovery.id} does not exist")
        self._check_status_change(self.discoveries[new_discovery.id], new_discovery, DISCOVERY_TRANSITIONS, "discovery")
        self._check_refs_exist(new_discovery.related_hypotheses, self.hypotheses, "hypothesis")
        self._check_refs_exist(new_discovery.related_predictions, self.predictions, "prediction")
        new = self._copy()
        new.discoveries[new_discovery.id] = copy.deepcopy(new_discovery)
        return new

    def update_dead_end(self, new_dead_end: DeadEnd) -> EpistemicGraph:
        """Replace a dead end's fields.

        Validates that all ``related_hypotheses`` and ``related_predictions``
        IDs exist.

        Args:
            new_dead_end: The updated dead end. Must have the same ``id``
                as an existing dead end.

        Returns:
            EpistemicGraph: A new graph instance with the updated dead end.

        Raises:
            BrokenReferenceError: If the dead end does not exist or if
                any referenced ID does not exist.
        """
        if new_dead_end.id not in self.dead_ends:
            raise BrokenReferenceError(f"DeadEnd {new_dead_end.id} does not exist")
        self._check_status_change(self.dead_ends[new_dead_end.id], new_dead_end, DEAD_END_TRANSITIONS, "dead_end")
        self._check_refs_exist(new_dead_end.related_hypotheses, self.hypotheses, "hypothesis")
        self._check_refs_exist(new_dead_end.related_predictions, self.predictions, "prediction")
        new = self._copy()
        new.dead_ends[new_dead_end.id] = copy.deepcopy(new_dead_end)
        return new

    # ── Remove mutations: safe deletion with ref checks ──────────

    def remove_prediction(self, pid: PredictionId) -> EpistemicGraph:
        """Remove a prediction from the graph.

        Tears down all backlinks (``Assumption.tested_by``,
        ``IndependenceGroup.member_predictions``) and scrubs references in
        objectives, dead ends, discoveries, observations, experiments, and
        any successor's ``supersedes``.
        No entity hard-blocks prediction removal.

        Args:
            pid: The prediction ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the prediction.

        Raises:
            BrokenReferenceError: If the prediction does not exist.
        """
        if pid not in self.predictions:
            raise BrokenReferenceError(f"Prediction {pid} does not exist")
        pred = self.predictions[pid]
        new = self._copy()
        del new.predictions[pid]
        for aid in pred.tests_assumptions:
            if aid in new.assumptions:
                new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
                new.assumptions[aid].tested_by.discard(pid)
        if pred.independence_group and pred.independence_group in new.independence_groups:
            gid = pred.independence_group
            new.independence_groups[gid] = copy.deepcopy(new.independence_groups[gid])
            new.independence_groups[gid].member_predictions.discard(pid)
        new._unlink("prediction", pid)
        return new

    def remove_hypothesis(self, cid: HypothesisId) -> EpistemicGraph:
        """Remove a hypothesis from the graph.

        Raises if any other hypothesis's ``depends_on`` or any prediction's
        ``hypothesis_ids`` still references this hypothesis. Callers must first
        update or remove all referencing entities.

        On success, tears down backlinks on assumptions and analyses,
        scrubs soft references in objectives, dead ends, discoveries,
        and independence group ``hypothesis_lineage`` annotations.

        Args:
            cid: The hypothesis ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the hypothesis.

        Raises:
            BrokenReferenceError: If the hypothesis does not exist or is still
                referenced by other hypotheses or predictions.
        """
        if cid not in self.hypotheses:
            raise BrokenReferenceError(f"Hypothesis {cid} does not exist")
        blocking_hypotheses = [
            c_id for c_id in self._linking("hypothesis", cid, "hypothesis", "depends_on")
            if c_id != cid
        ]
        blocking_preds = self._linking("hypothesis", cid, "prediction", "hypothesis_ids")
        if blocking_hypotheses or blocking_preds:
            raise _still_referenced(
                f"Hypothesis {cid}", hypotheses=blocking_hypotheses, predictions=blocking_preds
            )
        hypothesis = self.hypotheses[cid]
        new = self._copy()
        del new.hypotheses[cid]
        for aid in hypothesis.assumptions:
            if aid in new.assumptions:
                new.assumptions[aid] = copy.deepcopy(new.assumptions[aid])
                new.assumptions[aid].used_in_hypotheses.discard(cid)
        for anid in hypothesis.analyses:
            if anid in new.analyses:
                new.analyses[anid] = copy.deepcopy(new.analyses[anid])
                new.analyses[anid].hypotheses_covered.discard(cid)
        # Tear down bidirectional: objective.motivates_hypotheses
        for tid in hypothesis.objectives:
            if tid in new.objectives:
                new.objectives[tid] = copy.deepcopy(new.objectives[tid])
                new.objectives[tid].motivates_hypotheses.discard(cid)
        new._unlink("hypothesis", cid)
        return new

    def remove_assumption(self, aid: AssumptionId) -> EpistemicGraph:
        """Remove an assumption from the graph.

        Raises if any hypothesis, prediction, or other assumption still
        references this assumption. Scrubs ``assumption_lineage``
        annotations in independence groups on success.

        Args:
            aid: The assumption ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the assumption.

        Raises:
            BrokenReferenceError: If the assumption does not exist or is
                still referenced by hypotheses, predictions, or other assumptions.
        """
        if aid not in self.assumptions:
            raise BrokenReferenceError(f"Assumption {aid} does not exist")
        blocking_hypotheses = self._linking("assumption", aid, "hypothesis", "assumptions")
        blocking_preds = self._linking(
            "assumption", aid, "prediction", "tests_assumptions", "conditional_on"
        )
        blocking_assumptions = [
            a_id for a_id in self._linking("assumption", aid, "assumption", "depends_on")
            if a_id != aid
        ]
        if blocking_hypotheses or blocking_preds or blocking_assumptions:
            raise _still_referenced(
                f"Assumption {aid}", hypotheses=blocking_hypotheses, predictions=blocking_preds,
                assumptions=blocking_assumptions,
            )
        new = self._copy()
        del new.assumptions[aid]
        new._unlink("assumption", aid)
        return new

    def remove_parameter(self, pid: ParameterId) -> EpistemicGraph:
        """Remove a parameter from the graph.

        Raises if any analysis still references this parameter via
        ``uses_parameters``. On success, cleans up dangling
        ``parameter_constraints`` annotations on hypotheses.

        Args:
            pid: The parameter ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the parameter.

        Raises:
            BrokenReferenceError: If the parameter does not exist or is
                still used by analyses.
        """
        if pid not in self.parameters:
            raise BrokenReferenceError(f"Parameter {pid} does not exist")
        blocking_analyses = self._linking("parameter", pid, "analysis", "uses_parameters")
        if blocking_analyses:
            raise _still_referenced(f"Parameter {pid}", analyses=blocking_analyses)
        new = self._copy()
        del new.parameters[pid]
        new._unlink("parameter", pid)
        return new

    def remove_analysis(self, anid: AnalysisId) -> EpistemicGraph:
        """Remove an analysis from the graph.

        Raises if any hypothesis's ``analyses`` or any prediction's ``analysis``
        still references this analysis. Tears down
        ``Parameter.used_in_analyses`` backlinks on success.

        Args:
            anid: The analysis ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the analysis.

        Raises:
            BrokenReferenceError: If the analysis does not exist or is
                still referenced by hypotheses or predictions.
        """
        if anid not in self.analyses:
            raise BrokenReferenceError(f"Analysis {anid} does not exist")
        blocking_hypotheses = self._linking("analysis", anid, "hypothesis", "analyses")
        blocking_preds = self._linking("analysis", anid, "prediction", "analyses")
        if blocking_hypotheses or blocking_preds:
            raise _still_referenced(
                f"Analysis {anid}", hypotheses=blocking_hypotheses, predictions=blocking_preds
            )
        analysis = self.analyses[anid]
        new = self._copy()
        del new.analyses[anid]
        for pid in analysis.uses_parameters:
            if pid in new.parameters:
                new.parameters[pid] = copy.deepcopy(new.parameters[pid])
                new.parameters[pid].used_in_analyses.discard(anid)
        return new

    def remove_independence_group(self, gid: IndependenceGroupId) -> EpistemicGraph:
        """Remove an independence group from the graph.

        Raises if any prediction's ``independence_group`` or any pairwise
        separation still references this group.

        Args:
            gid: The independence group ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the group.

        Raises:
            BrokenReferenceError: If the group does not exist or is still
                referenced by predictions or separations.
        """
        if gid not in self.independence_groups:
            raise BrokenReferenceError(f"IndependenceGroup {gid} does not exist")
        blocking_preds = self._linking(
            "independence_group", gid, "prediction", "independence_group"
        )
        blocking_seps = self._linking(
            "independence_group", gid, "pairwise_separation", "group_a", "group_b", "others"
        )
        if blocking_preds or blocking_seps:
            raise _still_referenced(
                f"IndependenceGroup {gid}", predictions=blocking_preds, separations=blocking_seps
            )
        new = self._copy()
        del new.independence_groups[gid]
        return new

    def remove_objective(self, tid: ObjectiveId) -> EpistemicGraph:
        """Remove an objective from the graph.

        Scrubs ``Hypothesis.objectives`` references on any hypotheses that were
        motivated by this objective. Does not block on hypotheses. A hypothesis
        can survive without its motivating objective.

        Args:
            tid: The objective ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the objective.

        Raises:
            BrokenReferenceError: If the objective does not exist.
        """
        if tid not in self.objectives:
            raise BrokenReferenceError(f"Objective {tid} does not exist")
        new = self._copy()
        del new.objectives[tid]
        new._unlink("objective", tid)
        return new

    def remove_discovery(self, did: DiscoveryId) -> EpistemicGraph:
        """Remove a discovery from the graph.

        Discoveries are leaf entities. Nothing references them by ID, so
        removal is always safe.

        Args:
            did: The discovery ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the discovery.

        Raises:
            BrokenReferenceError: If the discovery does not exist.
        """
        if did not in self.discoveries:
            raise BrokenReferenceError(f"Discovery {did} does not exist")
        new = self._copy()
        del new.discoveries[did]
        new._unlink("discovery", did)
        return new

    def remove_dead_end(self, did: DeadEndId) -> EpistemicGraph:
        """Remove a dead end from the graph.

        Dead ends are leaf entities. Nothing references them by ID, so
        removal is always safe.

        Args:
            did: The dead end ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the dead end.

        Raises:
            BrokenReferenceError: If the dead end does not exist.
        """
        if did not in self.dead_ends:
            raise BrokenReferenceError(f"DeadEnd {did} does not exist")
        new = self._copy()
        del new.dead_ends[did]
        new._unlink("dead_end", did)
        return new

    def remove_pairwise_separation(self, sid: PairwiseSeparationId) -> EpistemicGraph:
        """Remove a pairwise separation record from the graph.

        Args:
            sid: The separation record ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the separation record.

        Raises:
            BrokenReferenceError: If the separation does not exist.
        """
        if sid not in self.pairwise_separations:
            raise BrokenReferenceError(f"PairwiseSeparation {sid} does not exist")
        new = self._copy()
        del new.pairwise_separations[sid]
        return new

    def register_observation(self, observation: Observation) -> EpistemicGraph:
        """Register a new observation in the graph.

        Validates that all referenced predictions, hypotheses, and assumptions
        exist. Updates bidirectional ``Prediction.observations`` backlinks.

        Args:
            observation: The observation to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered observation.

        Raises:
            DuplicateIdError: If ``observation.id`` already exists.
            BrokenReferenceError: If any referenced ID does not exist.
        """
        if observation.id in self.observations:
            raise DuplicateIdError(f"Observation {observation.id} already exists")
        self._check_refs_exist(observation.predictions, self.predictions, "prediction")
        self._check_refs_exist(observation.related_hypotheses, self.hypotheses, "hypothesis")
        self._check_refs_exist(observation.related_assumptions, self.assumptions, "assumption")
        if observation.experiment is not None and observation.experiment not in self.experiments:
            raise BrokenReferenceError(
                f"Observation references experiment {observation.experiment} which does not exist"
            )

        new = self._copy()
        stored = copy.deepcopy(observation)
        stored.sequence = new.last_sequence = self.last_sequence + 1
        new.observations[observation.id] = stored

        # Maintain bidirectional: prediction.observations
        for pid in observation.predictions:
            new._link_observation(pid, observation.id)

        # Maintain bidirectional: experiment.observations
        if observation.experiment is not None:
            new.experiments[observation.experiment] = copy.deepcopy(new.experiments[observation.experiment])
            new.experiments[observation.experiment].observations.add(observation.id)

        return new

    def update_observation(self, new_observation: Observation) -> EpistemicGraph:
        """Replace an observation's fields while maintaining bidirectional links.

        Diffs old vs new ``predictions`` sets and updates
        ``Prediction.observations`` backlinks accordingly.

        Args:
            new_observation: The updated observation. Must have the same
                ``id`` as an existing observation.

        Returns:
            EpistemicGraph: A new graph instance with the updated observation.

        Raises:
            BrokenReferenceError: If the observation does not exist or if
                any referenced ID does not exist.
        """
        if new_observation.id not in self.observations:
            raise BrokenReferenceError(f"Observation {new_observation.id} does not exist")
        self._check_status_change(self.observations[new_observation.id], new_observation, OBSERVATION_TRANSITIONS, "observation")
        old = self.observations[new_observation.id]
        self._check_refs_exist(new_observation.predictions, self.predictions, "prediction")
        self._check_refs_exist(new_observation.related_hypotheses, self.hypotheses, "hypothesis")
        self._check_refs_exist(new_observation.related_assumptions, self.assumptions, "assumption")
        if new_observation.experiment is not None and new_observation.experiment not in self.experiments:
            raise BrokenReferenceError(
                f"Observation references experiment {new_observation.experiment} which does not exist"
            )

        new = self._copy()
        updated = copy.deepcopy(new_observation)
        updated.sequence = old.sequence
        new.observations[new_observation.id] = updated

        # Diff prediction.observations backlinks
        for pid in old.predictions - new_observation.predictions:
            new._withdraw_observation(pid, new_observation.id)
        for pid in new_observation.predictions - old.predictions:
            new._link_observation(pid, new_observation.id)

        # Diff experiment.observations backlinks
        if old.experiment != new_observation.experiment:
            if old.experiment is not None and old.experiment in new.experiments:
                new.experiments[old.experiment] = copy.deepcopy(new.experiments[old.experiment])
                new.experiments[old.experiment].observations.discard(new_observation.id)
            if new_observation.experiment is not None:
                new.experiments[new_observation.experiment] = copy.deepcopy(new.experiments[new_observation.experiment])
                new.experiments[new_observation.experiment].observations.add(new_observation.id)

        return new

    def remove_observation(self, oid: ObservationId) -> EpistemicGraph:
        """Remove an observation from the graph.

        Tears down ``Prediction.observations`` backlinks. The predictions it
        bore on keep a note of its ID. Nothing hard-blocks the removal.

        Args:
            oid: The observation ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the observation.

        Raises:
            BrokenReferenceError: If the observation does not exist.
        """
        if oid not in self.observations:
            raise BrokenReferenceError(f"Observation {oid} does not exist")
        obs = self.observations[oid]
        new = self._copy()
        del new.observations[oid]
        # Tear down prediction.observations backlinks
        for pid in obs.predictions:
            new._withdraw_observation(pid, oid)
        # Tear down experiment.observations backlink
        if obs.experiment is not None and obs.experiment in new.experiments:
            new.experiments[obs.experiment] = copy.deepcopy(new.experiments[obs.experiment])
            new.experiments[obs.experiment].observations.discard(oid)
        new._unlink("observation", oid)
        return new

    def register_experiment(self, experiment: Experiment) -> EpistemicGraph:
        """Register a new experiment in the graph.

        Validates that all referenced predictions and assumptions exist.
        The ``observations`` field on the incoming entity is reset to an
        empty set: it is a backlink populated when ``Observation`` entities
        are registered with this experiment's ID.

        Args:
            experiment: The experiment to register. Must have a unique ``id``.

        Returns:
            EpistemicGraph: A new graph instance containing the registered experiment.

        Raises:
            DuplicateIdError: If ``experiment.id`` already exists.
            BrokenReferenceError: If any ``predictions_tested`` or
                ``assumptions_tested`` ID does not exist.
        """
        if experiment.id in self.experiments:
            raise DuplicateIdError(f"Experiment {experiment.id} already exists")
        self._check_refs_exist(experiment.predictions_tested, self.predictions, "prediction")
        self._check_refs_exist(experiment.assumptions_tested, self.assumptions, "assumption")
        if experiment.replicate_of and experiment.replicate_of not in self.experiments:
            raise BrokenReferenceError(
                f"Experiment {experiment.replicate_of} (replicate_of) does not exist"
            )

        new = self._copy()
        stored = copy.deepcopy(experiment)
        stored.observations = set()   # backlink — always starts empty
        new.experiments[experiment.id] = stored
        return new

    def update_experiment(self, new_experiment: Experiment) -> EpistemicGraph:
        """Replace an experiment's fields while preserving the observations backlink.

        Args:
            new_experiment: The updated experiment. Must have the same ``id``
                as an existing experiment.

        Returns:
            EpistemicGraph: A new graph instance with the updated experiment.

        Raises:
            BrokenReferenceError: If the experiment does not exist or if any
                ``predictions_tested`` or ``assumptions_tested`` ID does not exist.
        """
        if new_experiment.id not in self.experiments:
            raise BrokenReferenceError(f"Experiment {new_experiment.id} does not exist")
        self._check_status_change(self.experiments[new_experiment.id], new_experiment, EXPERIMENT_TRANSITIONS, "experiment")
        self._check_refs_exist(new_experiment.predictions_tested, self.predictions, "prediction")
        self._check_refs_exist(new_experiment.assumptions_tested, self.assumptions, "assumption")
        if new_experiment.replicate_of and new_experiment.replicate_of not in self.experiments:
            raise BrokenReferenceError(
                f"Experiment {new_experiment.replicate_of} (replicate_of) does not exist"
            )

        old = self.experiments[new_experiment.id]
        new = self._copy()
        stored = copy.deepcopy(new_experiment)
        stored.observations = old.observations.copy()  # preserve backlink
        new.experiments[new_experiment.id] = stored
        return new

    def remove_experiment(self, eid: ExperimentId) -> EpistemicGraph:
        """Remove an experiment from the graph.

        Clears ``Observation.experiment`` and any other experiment's
        ``replicate_of`` that referenced this experiment. The observations
        themselves are preserved.

        Args:
            eid: The experiment ID to remove.

        Returns:
            EpistemicGraph: A new graph instance without the experiment.

        Raises:
            BrokenReferenceError: If the experiment does not exist.
        """
        if eid not in self.experiments:
            raise BrokenReferenceError(f"Experiment {eid} does not exist")
        new = self._copy()
        del new.experiments[eid]
        new._unlink("experiment", eid)
        return new

    def transition_experiment(
        self, eid: ExperimentId, new_status: ExperimentStatus
    ) -> EpistemicGraph:
        """Change an experiment's lifecycle status.

        Args:
            eid: The experiment ID to transition.
            new_status: The new status to assign.

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the experiment does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if eid not in self.experiments:
            raise BrokenReferenceError(f"Experiment {eid} does not exist")
        self._check_transition(
            self.experiments[eid].status, new_status,
            EXPERIMENT_TRANSITIONS, "experiment", eid,
        )
        new = self._copy()
        new.experiments[eid] = copy.deepcopy(new.experiments[eid])
        new.experiments[eid].status = new_status
        return new

    def transition_observation(
        self, oid: ObservationId, new_status: ObservationStatus
    ) -> EpistemicGraph:
        """Change an observation's lifecycle status.

        Args:
            oid: The observation ID to transition.
            new_status: The new status to assign.

        Returns:
            EpistemicGraph: A new graph instance with the updated status.

        Raises:
            BrokenReferenceError: If the observation does not exist.
            InvariantViolation: If the transition is not allowed.
        """
        if oid not in self.observations:
            raise BrokenReferenceError(f"Observation {oid} does not exist")
        self._check_transition(
            self.observations[oid].status, new_status,
            OBSERVATION_TRANSITIONS, "observation", oid,
        )
        new = self._copy()
        new.observations[oid] = copy.deepcopy(new.observations[oid])
        new.observations[oid].status = new_status
        return new

    # ── Invariant checks ──────────────────────────────────────────

    @staticmethod
    def _validate_prediction_consistency(prediction: Prediction) -> None:
        """Guard against logically impossible prediction field combinations.

        These are single-entity structural impossibilities that can never
        be valid regardless of graph context. Enforced at mutation time
        (Fail Fast) so the graph never contains an incoherent prediction.

        Raises:
            InvariantViolation: If any field combination is logically impossible.
        """
        if prediction.tier == ConfidenceTier.FULLY_SPECIFIED and prediction.free_params != 0:
            raise InvariantViolation(
                f"FULLY_SPECIFIED prediction {prediction.id} has "
                f"{prediction.free_params} free params (must be 0)"
            )
        overlap = prediction.tests_assumptions & prediction.conditional_on
        if overlap:
            raise InvariantViolation(
                f"Prediction {prediction.id} cannot both test and condition "
                f"on the same assumptions: {sorted(overlap)}"
            )
        if (
            prediction.tier == ConfidenceTier.FIT_CHECK
            and prediction.evidence_kind
            in {EvidenceKind.NOVEL_PREDICTION, EvidenceKind.RETRODICTION}
        ):
            raise InvariantViolation(
                f"FIT_CHECK prediction {prediction.id} cannot have "
                f"evidence_kind={prediction.evidence_kind.value}: "
                f"only FIT_CONSISTENCY is valid"
            )

    @staticmethod
    def _check_evidence_recorded(prediction: Prediction, status: PredictionStatus) -> None:
        """Guard against adjudicating a prediction that has no recorded outcome.

        Raises:
            InvariantViolation: If ``status`` is an adjudicated one and the
                evidence its measurement regime calls for is missing.
        """
        if status not in ADJUDICATED:
            return
        if (
            prediction.measurement_regime == MeasurementRegime.MEASURED
            and prediction.observed is None
        ):
            raise InvariantViolation(
                f"Cannot transition prediction {prediction.id} to {status.value}: "
                f"MEASURED regime requires an observed value. Set 'status', 'observed' and "
                f"'adjudication_rationale' in one call"
            )
        if (
            prediction.measurement_regime == MeasurementRegime.BOUND_ONLY
            and prediction.observed_bound is None
        ):
            raise InvariantViolation(
                f"Cannot transition prediction {prediction.id} to {status.value}: "
                f"BOUND_ONLY regime requires observed_bound"
            )

    def _check_status_change(
        self, old: object, new: object, table: dict, entity_label: str
    ) -> None:
        """Hold an update to the same lifecycle rules as a transition.

        Without this, replacing an entity would be a way around the
        transition table, out of a terminal status included.

        Raises:
            InvariantViolation: If the status changed in a way the table
                does not allow.
        """
        if new.status != old.status:
            self._check_transition(old.status, new.status, table, entity_label, old.id)

    def _unlink(self, resource: str, identifier: str) -> None:
        """Take a record that is gone out of those that link to it, in place.

        Only for use on a fresh copy inside a mutation. A verdict goes on
        citing its evidence: what it was based on does not change.

        Args:
            resource: The resource key of the record that was removed.
            identifier: Its ID.
        """
        for owner, owner_id, name in sorted(self.referrers(resource, identifier)):
            if name not in forward_fields(owner):
                continue
            registry = getattr(self, COLLECTIONS[owner])
            if owner == "review":       # there is nothing left for it to be about
                del registry[owner_id]
                continue
            entity = registry[owner_id] = copy.deepcopy(registry[owner_id])
            linked = getattr(entity, name)
            if isinstance(linked, set):
                linked.discard(identifier)
            elif isinstance(linked, dict):
                linked.pop(identifier, None)
            else:
                setattr(entity, name, None)

    def _link_observation(self, pid: PredictionId, oid: ObservationId) -> None:
        """Add an observation to a prediction, in place.

        The first evidence also fixes what the prediction claimed at that
        moment. Only for use on a fresh copy inside a mutation.
        """
        prediction = self.predictions[pid] = copy.deepcopy(self.predictions[pid])
        if prediction.terms_at_evidence is None:
            prediction.terms_at_evidence = prediction_terms(prediction)
        prediction.observations.add(oid)
        prediction.withdrawn_observations.discard(oid)

    def _note_grounds(self, prediction: Prediction) -> None:
        """Keep what a decided prediction's hypotheses say, unless that is known, in place.

        Only for use on a fresh copy inside a mutation.
        """
        if prediction.status in ADJUDICATED:
            prediction.grounds = {**current_grounds(self, prediction), **prediction.grounds}

    def _withdraw_observation(self, pid: PredictionId, oid: ObservationId) -> None:
        """Take an observation off a prediction and note that it was there, in place.

        Only for use on a fresh copy inside a mutation.
        """
        if pid not in self.predictions:
            return
        prediction = self.predictions[pid] = copy.deepcopy(self.predictions[pid])
        prediction.observations.discard(oid)
        prediction.withdrawn_observations.add(oid)

    def _mark_superseded(self, pid: PredictionId) -> None:
        """Move a replaced prediction to SUPERSEDED, in place.

        Only for use on a fresh copy inside a mutation. Already-superseded
        predictions are left alone.
        """
        predecessor = self.predictions[pid]
        if PredictionStatus.SUPERSEDED in PREDICTION_TRANSITIONS[predecessor.status]:
            self.predictions[pid] = copy.deepcopy(predecessor)
            self.predictions[pid].status = PredictionStatus.SUPERSEDED

    @staticmethod
    def _check_transition(
        current: Enum, new: Enum, table: dict, entity_label: str, entity_id: str
    ) -> None:
        """Validate a status transition against an allowed-transitions table.

        Raises:
            InvariantViolation: If the transition is not allowed.
        """
        allowed = table.get(current, frozenset())
        if new not in allowed:
            reachable = " or ".join(sorted(status.value for status in allowed))
            raise InvariantViolation(
                f"Cannot transition {entity_label} {entity_id} from "
                f"{current.value} to {new.value}: it can go to {reachable}" if allowed else
                f"Cannot transition {entity_label} {entity_id} from "
                f"{current.value} to {new.value}: {current.value} is final"
            )

    def _check_refs_exist(self, ids: set, registry: dict, label: str) -> None:
        """Ensure every referenced ID exists in the target registry.

        Args:
            ids: Set of IDs to check.
            registry: The dictionary registry to check against.
            label: Human-readable name of the entity type (used in error messages).

        Raises:
            BrokenReferenceError: When one or more IDs are missing from
                the registry.
        """
        missing = ids - registry.keys()
        if missing:
            raise BrokenReferenceError(f"Non-existent {label}(s): {sorted(missing)}")

    def _check_no_cycle_with(self, hypothesis: Hypothesis) -> None:
        """Verify that adding this hypothesis would not create a dependency cycle.

        Walks the ``depends_on`` chain starting from the hypothesis's
        dependencies. If the walk encounters the hypothesis's own ID,
        a cycle would result.

        Args:
            hypothesis: The hypothesis about to be registered or updated.

        Raises:
            CycleError: If adding this hypothesis would create a dependency cycle.
        """
        visited: set[HypothesisId] = set()
        stack = list(hypothesis.depends_on)
        while stack:
            current = stack.pop()
            if current == hypothesis.id:
                raise CycleError(
                    f"Adding {hypothesis.id} would create a dependency cycle"
                )
            if current in visited:
                continue
            visited.add(current)
            upstream = self.hypotheses.get(current)
            if upstream:
                stack.extend(upstream.depends_on)

    def _check_no_assumption_cycle_with(self, assumption: Assumption) -> None:
        """Verify that adding this assumption would not create a dependency cycle.

        Walks the assumption ``depends_on`` chain. If the walk encounters
        the assumption's own ID, a cycle would result.

        Args:
            assumption: The assumption about to be registered or updated.

        Raises:
            CycleError: If adding this assumption would create a dependency
                cycle in the assumption graph.
        """
        visited: set[AssumptionId] = set()
        stack = list(assumption.depends_on)
        while stack:
            current = stack.pop()
            if current == assumption.id:
                raise CycleError(
                    f"Adding {assumption.id} would create a dependency cycle in assumptions"
                )
            if current in visited:
                continue
            visited.add(current)
            upstream = self.assumptions.get(current)
            if upstream:
                stack.extend(upstream.depends_on)

    def _check_separation(self, separation: PairwiseSeparation) -> None:
        """Raise unless a separation is of at least two groups, all of which exist."""
        if separation.group_a == separation.group_b:
            raise BrokenReferenceError("Pairwise separation requires two distinct groups")
        for gid in sorted(separation.groups):
            if gid not in self.independence_groups:
                raise BrokenReferenceError(f"Group {gid} does not exist")

    def _linking(self, resource: str, identifier: str, owner: str, *names: str) -> list[str]:
        """Return the IDs of the ``owner`` records whose ``names`` link to a record.

        Args:
            resource: The record's resource key.
            identifier: The record's ID.
            owner: The resource of the records that link to it.
            *names: The fields to count.

        Returns:
            list[str]: The IDs, sorted.
        """
        return sorted({
            owner_id for kind, owner_id, name in self.referrers(resource, identifier)
            if kind == owner and name in names
        })

    def _copy(self) -> EpistemicGraph:
        """Create a copy for copy-on-write mutation semantics.

        Each collection is a ``Layer``, and copying one copies only what was
        changed in it, so a mutation costs what it changes whatever the size
        of the graph. Entities are shared: each mutation method copies those
        whose fields it modifies (backlink updates, status transitions, field
        assignments).

        Returns:
            EpistemicGraph: A copy whose collections can be changed on their own.
        """
        copied = EpistemicGraph(
            version=self.version,
            **{attr: getattr(self, attr).copy() for attr in COLLECTIONS.values()},
        )
        copied._last_sequence = self._last_sequence
        copied.overview = self.overview
        return copied


def _still_referenced(what: str, **owners: list[str]) -> BrokenReferenceError:
    """Return the refusal to remove something, naming what still links to it by kind."""
    held = " and ".join(f"{kind} {', '.join(ids)}" for kind, ids in owners.items() if ids)
    return BrokenReferenceError(
        f"{what} is still referenced by {held}. Remove these links first, or keep it"
    )


# Domain exceptions live in errors.py. Imported at the top of this module.
# Re-exported here so that ``from episteme.epistemic.graph import <Error>``
# continues to work for any caller that imports directly from this module.
__all_errors__ = [
    "BrokenReferenceError",
    "CycleError",
    "DuplicateIdError",
    "EpistemicError",
    "InvariantViolation",
]
