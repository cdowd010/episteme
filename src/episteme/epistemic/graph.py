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
from ._rules import RULES
from .codec import COLLECTIONS, resource_of
from .errors import BrokenReferenceError, DuplicateIdError, InvariantViolation
from .evidence import parameter_snapshot
from .links import (
    BACKLINKS, CONDITIONED, HOLDING, RESTING_ON, backlinks, forward_fields, ids, ids_in, linkers,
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
    TRANSITIONS,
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
    are maintained automatically by the mutation methods. These treat every
    kind of record alike; what one kind has of its own is in ``_rules``.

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

    def register(self, entity: object) -> EpistemicGraph:
        """Add a record.

        Fields that the graph keeps itself, such as the other ends of links,
        are filled in whatever they hold.

        Args:
            entity: The record. Copied, so that whoever passes it cannot
                change what the graph holds.

        Returns:
            EpistemicGraph: A new graph with the record in it.

        Raises:
            DuplicateIdError: If its ID is taken.
            BrokenReferenceError: If it links to something that does not exist.
            CycleError: If it would depend on itself.
            InvariantViolation: If what it says cannot be.
        """
        resource = resource_of(entity)
        if entity.id in getattr(self, COLLECTIONS[resource]):
            raise DuplicateIdError(f"{_label(resource)} {entity.id} already exists")
        self._check_links(resource, entity)
        RULES[resource].check(self, entity, None)
        return self._with(resource, entity, None)

    def update(self, entity: object) -> EpistemicGraph:
        """Replace a record by one with the same ID.

        A new status has to be allowed from the old one, as in ``transition``.
        Fields that the graph keeps itself stay as they are.

        Args:
            entity: The record as it is to be.

        Returns:
            EpistemicGraph: A new graph with the record changed.

        Raises:
            BrokenReferenceError: If there is no such record, or it links to
                something that does not exist.
            CycleError: If it would depend on itself.
            InvariantViolation: If what it says cannot be, or the transition
                is not allowed.
        """
        resource = resource_of(entity)
        old = self._existing(resource, entity.id)
        if resource in TRANSITIONS and entity.status != old.status:
            self._check_transition(resource, old, entity)
        self._check_links(resource, entity)
        RULES[resource].check(self, entity, old)
        return self._with(resource, entity, old)

    def transition(self, resource: str, identifier: str, status: Enum) -> EpistemicGraph:
        """Change the status of a record.

        Args:
            resource: The record's resource key, such as ``"hypothesis"``.
            identifier: Its ID.
            status: The new status.

        Returns:
            EpistemicGraph: A new graph with the status changed.

        Raises:
            BrokenReferenceError: If there is no such record.
            InvariantViolation: If the transition is not allowed, or calls for
                something that is missing, such as evidence for a verdict.
        """
        old = self._existing(resource, identifier)
        if resource not in TRANSITIONS:
            raise InvariantViolation(f"{_label(resource)} {identifier} has no status")
        entity = replace(old, status=status)
        self._check_transition(resource, old, entity)
        return self._with(resource, entity, old)

    def remove(self, resource: str, identifier: str) -> EpistemicGraph:
        """Remove a record, and the links to it.

        Args:
            resource: The record's resource key, such as ``"hypothesis"``.
            identifier: Its ID.

        Returns:
            EpistemicGraph: A new graph without the record.

        Raises:
            BrokenReferenceError: If there is no such record, or others make no
                sense without it (see ``links.HOLDING``).
        """
        old = self._existing(resource, identifier)
        self._check_not_needed(resource, identifier)
        new = self._copy()
        del getattr(new, COLLECTIONS[resource])[identifier]
        new._relink(resource, old, None)
        new._unlink(resource, identifier)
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
        """Record what came out of running an analysis.

        Along with it goes the state of the parameters it uses, which is what
        it is later found to be out of date by.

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
        analysis = copy.deepcopy(self._existing("analysis", anid))
        analysis.last_result = copy.deepcopy(result)
        analysis.last_result_sha = git_sha
        analysis.last_result_date = result_date
        analysis.last_result_parameters = (
            parameter_snapshot(self, analysis) if parameters is None else dict(parameters)
        )
        new = self._copy()
        new.analyses[anid] = analysis
        return new

    # ── What each mutation comes down to ──────────────────────────

    def _existing(self, resource: str, identifier: str) -> object:
        """Return a record that has to be there.

        Raises:
            BrokenReferenceError: If it is not.
        """
        entity = getattr(self, COLLECTIONS[resource]).get(identifier)
        if entity is None:
            raise BrokenReferenceError(f"{_label(resource)} {identifier} does not exist")
        return entity

    def _with(self, resource: str, entity: object, old: object | None) -> EpistemicGraph:
        """Return a new graph with a record in it that was found to be in order.

        Args:
            resource: The record's resource key.
            entity: The record. Copied.
            old: What it takes the place of. ``None`` if it is new.
        """
        new = self._copy()
        stored = copy.deepcopy(entity)
        for name in backlinks(resource):
            setattr(stored, name, set(getattr(old, name)) if old else set())
        getattr(new, COLLECTIONS[resource])[stored.id] = stored
        RULES[resource].settle(new, stored, old)
        new._relink(resource, old, stored)
        return new

    def _relink(self, resource: str, old: object | None, new: object | None) -> None:
        """Bring the other ends of a record's links up to date, in place.

        Only for use on a fresh copy inside a mutation.

        Args:
            resource: The record's resource key.
            old: The record as it was. ``None`` if it is new.
            new: The record as it is. ``None`` if it was removed.
        """
        identifier = (new or old).id
        for owner, forward, target, backward in BACKLINKS:
            if owner != resource:
                continue
            before = set(ids_in(getattr(old, forward))) if old else set()
            after = set(ids_in(getattr(new, forward))) if new else set()
            registry = getattr(self, COLLECTIONS[target])
            for other in sorted(before ^ after):
                if other in registry:
                    linked = registry[other] = copy.deepcopy(registry[other])
                    RULES[target].relink(linked, backward, identifier, other in after)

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
            if RULES[owner].goes_along:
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

    # ── Checks before a mutation ──────────────────────────────────

    def _check_links(self, resource: str, entity: object) -> None:
        """Refuse a record that links to something that does not exist.

        Raises:
            BrokenReferenceError: Naming what is missing, and the field.
        """
        for name, target in forward_fields(resource).items():
            if name == "superseded_by":
                # In a batch, what takes its place may come later. The checks see to it.
                continue
            registry = getattr(self, COLLECTIONS[target])
            missing = sorted(other for other in ids_in(getattr(entity, name)) if other not in registry)
            if missing:
                raise BrokenReferenceError(
                    f"{_label(target)} {', '.join(missing)} "
                    f"{'does' if len(missing) == 1 else 'do'} not exist (given in {name!r})"
                )

    def _check_not_needed(self, resource: str, identifier: str) -> None:
        """Refuse to remove a record that others make no sense without.

        Raises:
            BrokenReferenceError: Naming them, by kind.
        """
        needed_by: dict[str, dict[str, None]] = {}
        for owner, owner_id, name in sorted(self.referrers(resource, identifier)):
            if (owner, name) in HOLDING and (owner, owner_id) != (resource, identifier):
                needed_by.setdefault(COLLECTIONS[owner], {})[owner_id] = None
        if needed_by:
            held = " and ".join(
                f"{kind.replace('_', ' ')} {', '.join(found)}" for kind, found in needed_by.items()
            )
            raise BrokenReferenceError(
                f"{_label(resource)} {identifier} is still referenced by {held}. "
                f"Remove these links first, or keep it"
            )

    @staticmethod
    def _check_transition(resource: str, old: object, new: object) -> None:
        """Refuse a change of status that is not allowed, or lacks what it calls for.

        Args:
            resource: The record's resource key.
            old: The record as it is.
            new: The same with its new status.

        Raises:
            InvariantViolation: Saying where it can go, or what is missing.
        """
        allowed = TRANSITIONS[resource].get(old.status, frozenset())
        if new.status not in allowed:
            onward = (
                f"it can go to {' or '.join(sorted(status.value for status in allowed))}"
                if allowed else f"{old.status.value} is final"
            )
            raise InvariantViolation(
                f"Cannot transition {resource} {old.id} from {old.status.value} "
                f"to {new.status.value}: {onward}"
            )
        RULES[resource].check_status(new)

    # ── Helpers ───────────────────────────────────────────────────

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


def _label(resource: str) -> str:
    """Return the name of a resource as it begins a sentence: ``"Dead end"``."""
    return resource.replace("_", " ").capitalize()
