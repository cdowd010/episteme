"""Value types and type aliases for the epistemic domain.

No external dependencies. No I/O. Pure data definitions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from hashlib import sha256
from typing import NewType


# ── Typed identifiers ─────────────────────────────────────────────
# NewType gives nominal typing: HypothesisId and AnalysisId are both str at
# runtime, but the type checker treats them as distinct types.

HypothesisId = NewType("HypothesisId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.Hypothesis`."""

AssumptionId = NewType("AssumptionId", str)
"""Nominal identifier for an :class:`~episteme.epistemic.model.Assumption`."""

PredictionId = NewType("PredictionId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.Prediction`."""

ObjectiveId = NewType("ObjectiveId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.Objective`."""

DiscoveryId = NewType("DiscoveryId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.Discovery`."""

AnalysisId = NewType("AnalysisId", str)
"""Nominal identifier for an :class:`~episteme.epistemic.model.Analysis`."""

IndependenceGroupId = NewType("IndependenceGroupId", str)
"""Nominal identifier for an :class:`~episteme.epistemic.model.IndependenceGroup`."""

ParameterId = NewType("ParameterId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.Parameter`."""

DeadEndId = NewType("DeadEndId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.DeadEnd`."""

AcceptanceId = NewType("AcceptanceId", str)
"""Nominal identifier for an :class:`~episteme.epistemic.model.Acceptance`."""

ReviewId = NewType("ReviewId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.Review`."""

PairwiseSeparationId = NewType("PairwiseSeparationId", str)
"""Nominal identifier for a :class:`~episteme.epistemic.model.PairwiseSeparation`."""

ObservationId = NewType("ObservationId", str)
"""Nominal identifier for an :class:`~episteme.epistemic.model.Observation`."""

ExperimentId = NewType("ExperimentId", str)
"""Nominal identifier for an :class:`~episteme.epistemic.model.Experiment`."""



# ── Severity ──────────────────────────────────────────────────────

class Severity(Enum):
    """Severity levels used by findings across validation and checks.

    INFO:
        Non-blocking context that helps explain system state.
    WARNING:
        A potential issue that should be reviewed, but does not invalidate
        the project state by itself.
    CRITICAL:
        A blocking integrity violation that should prevent normal workflows
        until fixed.
    """

    INFO = auto()
    WARNING = auto()
    CRITICAL = auto()


@dataclass
class Finding:
    """A single validation or health-check result.

    Findings are the universal unit of diagnostic output across the entire
    Episteme system: domain invariant validators, payload schema checks,
    health reports, and coverage analyses all produce ``Finding`` instances.

    Attributes:
        severity: The importance level of this finding (INFO, WARNING, or
            CRITICAL). CRITICAL findings block mutations; WARNING and INFO
            are advisory.
        source: A slash-delimited path identifying where the issue was
            detected, e.g. ``"predictions/P-001"`` or ``"payload/hypothesis"``.
        message: A human-readable description of what was found and why
            it matters.
        accepted: Why someone has accepted it as it is (see ``Acceptance``),
            or ``None`` while it is open.
    """
    severity: Severity
    source: str
    message: str
    accepted: str | None = None

    @property
    def code(self) -> str:
        """A short name to refer to the finding by. It changes with the message."""
        return sha256(f"{self.source}\n{self.message}".encode()).hexdigest()[:8]


# ── Query result types ────────────────────────────────────────────


@dataclass
class RefutationImpact:
    """Blast radius when a prediction is refuted.

    The first three are what it was derived from: something in there is wrong.
    The last two may fall along with it.

    Attributes:
        hypothesis_ids: Direct hypotheses jointly implying the prediction.
        hypothesis_ancestors: Transitive ancestors via ``depends_on``,
            excluding the direct ``hypothesis_ids``.
        implicit_assumptions: All assumptions in the full derivation chain.
        dependent_hypotheses: Hypotheses built on the direct ones.
        dependent_predictions: Other predictions that follow from the direct
            hypotheses, or from those built on them.
    """
    hypothesis_ids: set[str]
    hypothesis_ancestors: set[str]
    implicit_assumptions: set[str]
    dependent_hypotheses: set[str] = field(default_factory=set)
    dependent_predictions: set[str] = field(default_factory=set)


@dataclass
class AssumptionSupportStatus:
    """Dependency and test coverage of a single assumption.

    Attributes:
        direct_hypotheses: Hypotheses that directly reference this assumption.
        dependent_predictions: Predictions whose derivation chain includes
            this assumption.
        tested_by: Predictions that explicitly test this assumption.
    """
    direct_hypotheses: set[str]
    dependent_predictions: set[str]
    tested_by: set[str]


@dataclass
class ParameterImpact:
    """Blast radius of a parameter change.

    Attributes:
        stale_analyses: Analyses that use this parameter.
        constrained_hypotheses: Hypotheses with threshold annotations
            on this parameter.
        affected_hypotheses: Union of hypotheses covered by stale analyses
            and constrained hypotheses.
        affected_predictions: Downstream predictions in the chain of
            affected hypotheses, plus predictions directly linked to
            stale analyses.
    """
    stale_analyses: set[str]
    constrained_hypotheses: set[str]
    affected_hypotheses: set[str]
    affected_predictions: set[str]


# ── Confidence tiers ──────────────────────────────────────────────

class ConfidenceTier(Enum):
    """How strongly a prediction is constrained.

    FULLY_SPECIFIED: Zero free parameters. Pure prediction from hypotheses.
    CONDITIONAL: Valid only if explicitly stated assumptions hold, or
        parameterized with free degrees of freedom (``free_params > 0``).
    FIT_CHECK: Agreement unsurprising. The model was tuned/calibrated
        to match this data. The only valid ``EvidenceKind`` pairing is
        ``FIT_CONSISTENCY``. Retrodiction (``RETRODICTION``) is a
        distinct and stronger form of evidence that belongs under
        ``FULLY_SPECIFIED`` or ``CONDITIONAL``, not ``FIT_CHECK``.
    """
    FULLY_SPECIFIED = "fully_specified"
    CONDITIONAL = "conditional"
    FIT_CHECK = "fit_check"


# ── Evidence classification ───────────────────────────────────────

class EvidenceKind(Enum):
    """How a prediction relates temporally and methodologically to data.

    NOVEL_PREDICTION:
        Forecast generated before relevant measurements existed.
    RETRODICTION:
        Explanation of already-observed data that was not used to fit
        parameters for this prediction.
    FIT_CONSISTENCY:
        Agreement with data that was part of fitting/calibration and is
        therefore supportive but weak as independent evidence.
    """

    NOVEL_PREDICTION = "novel_prediction"
    RETRODICTION = "retrodiction"
    FIT_CONSISTENCY = "fit_consistency"


class MeasurementRegime(Enum):
    """What kind of empirical evidence form applies to this prediction.

    MEASURED:
        The relevant evidence is a direct value (quantitative or
        categorical). While status is PENDING/NOT_YET_TESTABLE,
        observed may still be absent; once adjudicated
        (CONFIRMED/STRESSED/REFUTED), observed should be present.
    BOUND_ONLY:
        The relevant evidence is an upper/lower bound, not a point estimate.
        While status is PENDING/NOT_YET_TESTABLE, observed_bound may still be
        absent; once adjudicated (CONFIRMED/STRESSED/REFUTED), observed_bound
        should be present.
    UNMEASURED:
        No direct measurement path or bound result is currently available.
    """

    MEASURED = "measured"
    BOUND_ONLY = "bound_only"
    UNMEASURED = "unmeasured"


class PredictionStatus(Enum):
    """Lifecycle state of a prediction as evidence accumulates.

    CONFIRMED:
        Current evidence supports the prediction.
    STRESSED:
        Evidence introduces tension but does not yet decisively refute it.
    REFUTED:
        Evidence contradicts the prediction.
    INCONCLUSIVE:
        There is evidence, and it cannot tell. The outcome is too close to
        call, or the test turned out not to be a fair one.
    PENDING:
        Awaiting decisive evidence.
    NOT_YET_TESTABLE:
        No feasible experiment or observation currently exists.
    SUPERSEDED:
        Replaced by a refined or updated prediction via ``supersedes``.
    """

    CONFIRMED = "confirmed"
    STRESSED = "stressed"
    REFUTED = "refuted"
    INCONCLUSIVE = "inconclusive"
    PENDING = "pending"
    NOT_YET_TESTABLE = "not_yet_testable"
    SUPERSEDED = "superseded"


class DeadEndStatus(Enum):
    """State of a dead-end investigation record.

    ACTIVE:
        The line of investigation is currently tracked as unresolved.
    RESOLVED:
        The dead end has been addressed and closed with rationale.
    ARCHIVED:
        Kept only for historical provenance.
    """

    ACTIVE = "active"
    RESOLVED = "resolved"
    ARCHIVED = "archived"


class ObjectiveKind(Enum):
    """What type of research objective this is.

    EXPLANATORY:
        A theoretical framework that explains phenomena and generates
        hypotheses. The traditional notion of a scientific theory.
    GOAL:
        A concrete target outcome with success criteria, e.g.
        "reduce fuel consumption ≥20%" or "find a treatment for X".
    EXPLORATORY:
        An open-ended investigation to characterise or understand
        a domain, e.g. "map the soil microbiome at site X".
    """

    EXPLANATORY = "explanatory"  # traditional scientific theory
    GOAL = "goal"                # target outcome with success criteria
    EXPLORATORY = "exploratory"  # open-ended investigation


class ObjectiveStatus(Enum):
    """Lifecycle state of an objective in the research program.

    ACTIVE:
        Currently under active development or evaluation.
    REFINED:
        Updated from an earlier formulation while preserving continuity.
    ABANDONED:
        No longer pursued due to lack of explanatory or predictive value.
    SUPERSEDED:
        Replaced by a better objective/framework.
    ACHIEVED:
        Success criteria met (primarily for GOAL objectives).
    INFEASIBLE:
        Determined to be unachievable with current knowledge or
        constraints (primarily for GOAL objectives).
    DEFERRED:
        Paused but not abandoned. May be resumed later.
    """

    ACTIVE = "active"         # currently under investigation
    REFINED = "refined"       # initial formulation has been updated
    ABANDONED = "abandoned"   # no longer pursued
    SUPERSEDED = "superseded" # replaced by a better framework
    ACHIEVED = "achieved"     # success criteria met
    INFEASIBLE = "infeasible" # determined unachievable
    DEFERRED = "deferred"     # paused, not abandoned


class DiscoveryStatus(Enum):
    """Progress state of a discovery artifact.

    NEW:
        Recently recorded and not yet integrated into formal structures.
    INTEGRATED:
        Mapped into hypotheses/predictions or otherwise incorporated into the graph.
    ARCHIVED:
        Retained for provenance, with no active integration work.
    """

    NEW = "new"                    # recently found, not yet integrated into the graph
    INTEGRATED = "integrated"      # incorporated as hypotheses or predictions
    ARCHIVED = "archived"          # historical record only


class HypothesisStatus(Enum):
    """Lifecycle state of an individual hypothesis.

    ACTIVE:
        Hypothesis is current and considered usable by downstream artifacts.
    REVISED:
        Hypothesis text/semantics changed; dependent entities may require review.
    RETRACTED:
        Hypothesis is invalidated and should not be relied upon.
    DEFERRED:
        Investigation paused but not abandoned. May be resumed later.
    """

    ACTIVE = "active"        # normal, in-use
    REVISED = "revised"      # statement updated; downstream may need re-evaluation
    RETRACTED = "retracted"  # found to be wrong; predictions citing it are broken
    DEFERRED = "deferred"    # paused, not abandoned


class HypothesisType(Enum):
    """Structural role a hypothesis plays in derivation graphs.

    FOUNDATIONAL:
        A base hypothesis that should not depend on other hypotheses.
    DERIVED:
        A hypothesis whose justification depends on one or more other hypotheses.
    """

    FOUNDATIONAL = "foundational"  # axiomatic starting point; must not depend on other hypotheses
    DERIVED = "derived"            # follows from other hypotheses via depends_on


class HypothesisCategory(Enum):
    """High-level semantic category of a hypothesis.

    QUANTITATIVE:
        Hypothesis makes a quantitative statement and is typically tied to
        analyses, parameters, or thresholds.
    QUALITATIVE:
        Hypothesis is conceptual, structural, or descriptive rather than numeric.
    """

    QUANTITATIVE = "quantitative"    # a quantitative assertion; should have linked analyses
    QUALITATIVE = "qualitative"


class AssumptionType(Enum):
    """Whether an assumption is empirical or methodological in nature.

    EMPIRICAL:
        In principle testable/falsifiable by observation or experiment.
    METHODOLOGICAL:
        A modeling convention, procedural choice, or analysis framing
        assumption.
    """

    EMPIRICAL = "empirical"        # can in principle be falsified by observation
    METHODOLOGICAL = "methodological"   # a choice of method or modelling convention


class AssumptionStatus(Enum):
    """Lifecycle state of an assumption in the epistemic graph.

    ACTIVE:
        Assumption is accepted and in use. Default state.
    QUESTIONED:
        Evidence or analysis has cast doubt on this assumption, but it
        has not been decisively falsified. Downstream entities should be
        reviewed.
    FALSIFIED:
        Testing evidence has shown this assumption does not hold.
        Predictions conditional on it and hypotheses referencing it
        should be re-evaluated.
    RETIRED:
        No longer relevant to the current research scope. Kept for
        provenance only.
    """

    ACTIVE = "active"
    QUESTIONED = "questioned"
    FALSIFIED = "falsified"
    RETIRED = "retired"


class Fault(Enum):
    """What a refuted prediction speaks against, if not what it was made to test.

    DERIVATION:
        The step from the hypothesis to the prediction, such as a wrong
        estimate of how large an effect would be.
    TEST:
        The test, such as an instrument that could not have shown it.
    """

    DERIVATION = "derivation"
    TEST = "test"


class SourceRead(Enum):
    """How far whoever recorded what a source says has read it.

    FULL:
        All of it.
    PART:
        The parts that matter here.
    ABSTRACT:
        No more than its abstract or a summary.
    SECONDHAND:
        Nothing of it, only what others say about it.
    """

    FULL = "full"
    PART = "part"
    ABSTRACT = "abstract"
    SECONDHAND = "secondhand"


class ReviewStatus(Enum):
    """Whether a review still says what the one who gave it thinks.

    STANDING:
        It does. Default state.
    WITHDRAWN:
        It no longer does. An objection is closed that way.
    """

    STANDING = "standing"
    WITHDRAWN = "withdrawn"


class Criticality(Enum):
    """How load-bearing an assumption is within the epistemic graph.

    LOW:
        Assumption supports a narrow or peripheral part of the project.
    MODERATE:
        Assumption underpins a meaningful portion of the reasoning chain.
    HIGH:
        Assumption is a major structural dependency. Many hypotheses and
        predictions rest on it.
    LOAD_BEARING:
        Assumption is a single point of failure. If it falls, a large
        fraction of the project's conclusions are invalidated.
    """

    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    LOAD_BEARING = "load_bearing"


class ObservationStatus(Enum):
    """Lifecycle state of an empirical observation.

    PRELIMINARY:
        Initial observation that has not yet been validated or replicated.
    VALIDATED:
        Observation has been checked, replicated, or confirmed by
        independent means.
    DISPUTED:
        The observation's validity or interpretation is contested.
    RETRACTED:
        Observation has been withdrawn due to error or fraud.
    """

    PRELIMINARY = "preliminary"
    VALIDATED = "validated"
    DISPUTED = "disputed"
    RETRACTED = "retracted"


# ── Status transition tables ──────────────────────────────────────
# Each mapping defines the set of statuses reachable from a given status.
# A missing key or empty set means the status is terminal.


PREDICTION_TRANSITIONS: dict[PredictionStatus, frozenset[PredictionStatus]] = {
    PredictionStatus.PENDING: frozenset({
        PredictionStatus.CONFIRMED,
        PredictionStatus.STRESSED,
        PredictionStatus.REFUTED,
        PredictionStatus.INCONCLUSIVE,
        PredictionStatus.NOT_YET_TESTABLE,
        PredictionStatus.SUPERSEDED,
    }),
    PredictionStatus.NOT_YET_TESTABLE: frozenset({
        PredictionStatus.PENDING,
        PredictionStatus.SUPERSEDED,        # replaced before it could be tested
    }),
    PredictionStatus.CONFIRMED: frozenset({
        PredictionStatus.STRESSED,
        PredictionStatus.REFUTED,
        PredictionStatus.INCONCLUSIVE,
        PredictionStatus.PENDING,           # re-evaluation
        PredictionStatus.SUPERSEDED,
    }),
    PredictionStatus.STRESSED: frozenset({
        PredictionStatus.CONFIRMED,
        PredictionStatus.REFUTED,
        PredictionStatus.INCONCLUSIVE,
        PredictionStatus.PENDING,           # re-evaluation
        PredictionStatus.SUPERSEDED,
    }),
    PredictionStatus.INCONCLUSIVE: frozenset({
        PredictionStatus.CONFIRMED,         # more evidence settled it
        PredictionStatus.STRESSED,
        PredictionStatus.REFUTED,
        PredictionStatus.PENDING,
        PredictionStatus.SUPERSEDED,        # replaced by a sharper test
    }),
    # Not SUPERSEDED: a better prediction does not undo the refutation of this one.
    PredictionStatus.REFUTED: frozenset({
        PredictionStatus.INCONCLUSIVE,      # the evidence was not that clear after all
        PredictionStatus.PENDING,           # re-test with new evidence
    }),
    PredictionStatus.SUPERSEDED: frozenset(),   # terminal
}


HYPOTHESIS_TRANSITIONS: dict[HypothesisStatus, frozenset[HypothesisStatus]] = {
    HypothesisStatus.ACTIVE: frozenset({
        HypothesisStatus.REVISED,
        HypothesisStatus.RETRACTED,
        HypothesisStatus.DEFERRED,
    }),
    HypothesisStatus.REVISED: frozenset({
        HypothesisStatus.ACTIVE,            # further revision accepted
        HypothesisStatus.RETRACTED,
        HypothesisStatus.DEFERRED,
    }),
    HypothesisStatus.DEFERRED: frozenset({
        HypothesisStatus.ACTIVE,            # resume
        HypothesisStatus.RETRACTED,
    }),
    HypothesisStatus.RETRACTED: frozenset(),    # terminal
}


OBJECTIVE_TRANSITIONS: dict[ObjectiveStatus, frozenset[ObjectiveStatus]] = {
    ObjectiveStatus.ACTIVE: frozenset({
        ObjectiveStatus.REFINED,
        ObjectiveStatus.ABANDONED,
        ObjectiveStatus.SUPERSEDED,
        ObjectiveStatus.ACHIEVED,
        ObjectiveStatus.INFEASIBLE,
        ObjectiveStatus.DEFERRED,
    }),
    ObjectiveStatus.REFINED: frozenset({
        ObjectiveStatus.ACTIVE,
        ObjectiveStatus.ABANDONED,
        ObjectiveStatus.SUPERSEDED,
        ObjectiveStatus.ACHIEVED,
        ObjectiveStatus.INFEASIBLE,
        ObjectiveStatus.DEFERRED,
    }),
    ObjectiveStatus.DEFERRED: frozenset({
        ObjectiveStatus.ACTIVE,             # resume
        ObjectiveStatus.ABANDONED,
    }),
    ObjectiveStatus.ABANDONED: frozenset(),     # terminal
    ObjectiveStatus.SUPERSEDED: frozenset(),    # terminal
    ObjectiveStatus.ACHIEVED: frozenset(),      # terminal
    ObjectiveStatus.INFEASIBLE: frozenset(),    # terminal
}


REVIEW_TRANSITIONS: dict[ReviewStatus, frozenset[ReviewStatus]] = {
    ReviewStatus.STANDING: frozenset({ReviewStatus.WITHDRAWN}),
    ReviewStatus.WITHDRAWN: frozenset(),        # terminal: give a new one
}


ASSUMPTION_TRANSITIONS: dict[AssumptionStatus, frozenset[AssumptionStatus]] = {
    AssumptionStatus.ACTIVE: frozenset({
        AssumptionStatus.QUESTIONED,
        AssumptionStatus.FALSIFIED,
        AssumptionStatus.RETIRED,
    }),
    AssumptionStatus.QUESTIONED: frozenset({
        AssumptionStatus.ACTIVE,            # doubt resolved
        AssumptionStatus.FALSIFIED,
        AssumptionStatus.RETIRED,
    }),
    AssumptionStatus.FALSIFIED: frozenset(),    # terminal
    AssumptionStatus.RETIRED: frozenset(),      # terminal
}


OBSERVATION_TRANSITIONS: dict[ObservationStatus, frozenset[ObservationStatus]] = {
    ObservationStatus.PRELIMINARY: frozenset({
        ObservationStatus.VALIDATED,
        ObservationStatus.DISPUTED,
        ObservationStatus.RETRACTED,
    }),
    ObservationStatus.VALIDATED: frozenset({
        ObservationStatus.DISPUTED,
        ObservationStatus.RETRACTED,
    }),
    ObservationStatus.DISPUTED: frozenset({
        ObservationStatus.VALIDATED,         # dispute resolved
        ObservationStatus.RETRACTED,
    }),
    ObservationStatus.RETRACTED: frozenset(),   # terminal
}


DISCOVERY_TRANSITIONS: dict[DiscoveryStatus, frozenset[DiscoveryStatus]] = {
    DiscoveryStatus.NEW: frozenset({
        DiscoveryStatus.INTEGRATED,
        DiscoveryStatus.ARCHIVED,
    }),
    DiscoveryStatus.INTEGRATED: frozenset({
        DiscoveryStatus.ARCHIVED,
    }),
    DiscoveryStatus.ARCHIVED: frozenset(),      # terminal
}


DEAD_END_TRANSITIONS: dict[DeadEndStatus, frozenset[DeadEndStatus]] = {
    DeadEndStatus.ACTIVE: frozenset({
        DeadEndStatus.RESOLVED,
        DeadEndStatus.ARCHIVED,
    }),
    DeadEndStatus.RESOLVED: frozenset({
        DeadEndStatus.ARCHIVED,
    }),
    DeadEndStatus.ARCHIVED: frozenset(),        # terminal
}


class ExperimentStatus(Enum):
    """Lifecycle state of a physical experiment.

    PLANNED:
        The experiment has been designed and recorded but not yet run.
        Allows AI agents and researchers to express intent before execution.
    RUNNING:
        The experiment is actively being conducted.
    COMPLETE:
        The experiment concluded and observations have been recorded.
    ABANDONED:
        The experiment was halted before completion. Observations recorded
        up to that point remain valid.
    """

    PLANNED = "planned"
    RUNNING = "running"
    COMPLETE = "complete"
    ABANDONED = "abandoned"


EXPERIMENT_TRANSITIONS: dict[ExperimentStatus, frozenset[ExperimentStatus]] = {
    ExperimentStatus.PLANNED: frozenset({
        ExperimentStatus.RUNNING,
        ExperimentStatus.ABANDONED,
    }),
    ExperimentStatus.RUNNING: frozenset({
        ExperimentStatus.COMPLETE,
        ExperimentStatus.ABANDONED,
    }),
    ExperimentStatus.COMPLETE: frozenset(),     # terminal
    ExperimentStatus.ABANDONED: frozenset(),    # terminal
}


TRANSITIONS: dict[str, dict] = {
    "hypothesis": HYPOTHESIS_TRANSITIONS,
    "assumption": ASSUMPTION_TRANSITIONS,
    "prediction": PREDICTION_TRANSITIONS,
    "observation": OBSERVATION_TRANSITIONS,
    "objective": OBJECTIVE_TRANSITIONS,
    "discovery": DISCOVERY_TRANSITIONS,
    "dead_end": DEAD_END_TRANSITIONS,
    "experiment": EXPERIMENT_TRANSITIONS,
    "review": REVIEW_TRANSITIONS,
}
"""The transitions of each resource that has a lifecycle, by its resource key."""
