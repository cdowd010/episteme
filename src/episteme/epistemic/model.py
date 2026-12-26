"""Core epistemic entities.

Relationships are ID references, not object references. To traverse
the graph, go through the EpistemicGraph.

Native Python collections throughout: set, list, dict. The graph is
the encapsulation boundary, not the type system.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .types import (
    AnalysisId,
    AssumptionId,
    AssumptionStatus,
    AssumptionType,
    AcceptanceId,
    HypothesisCategory,
    HypothesisId,
    HypothesisStatus,
    HypothesisType,
    ConfidenceTier,
    Criticality,
    Fault,
    DeadEndId,
    DeadEndStatus,
    DiscoveryId,
    DiscoveryStatus,
    EvidenceKind,
    ExperimentId,
    ExperimentStatus,
    IndependenceGroupId,
    MeasurementRegime,
    ObservationId,
    ObservationStatus,
    ParameterId,
    PairwiseSeparationId,
    PredictionId,
    PredictionStatus,
    ObjectiveId,
    ObjectiveKind,
    ObjectiveStatus,
    ReviewId,
    ReviewStatus,
    SourceRead,
)

BACKLINK = {"managed_by": "the graph, from the entities that link here"}
"""Field metadata marking a reverse link that only the graph may write."""

SEQUENCE = {"managed_by": "the graph, when the entity is registered"}
"""Field metadata marking the place of an entity in the order of registration."""

GIVEN = {"managed_by": "reviews: `episteme review`, or the review tool"}
"""Metadata of a field that is filled in when a review is given or answered."""

PAST = {"managed_by": "version 0.3. Reviews are records of their own now", "in_history": True}
"""Metadata of a field that is read in older records, and no longer written."""

TODAY = {"defaults_to": "today"}
"""Metadata of a date that is today's unless one is given."""

UNLESS_READ = {
    "may_be_empty": True, "defaults_to": "nothing, if `source_read` is given",
}
"""Metadata of a value that only what a source says can do without."""

IF_GIVEN = {"if_given": True}
"""Metadata of a field that a record within an entity did not have at first.

It is left out of what is stored unless it holds something, so that what an
earlier version wrote still reads the same as the log says it was written.
"""


@dataclass
class AdjudicationRationale:
    """Why a prediction was adjudicated the way it was, in checkable form.

    A free-text rationale is easy to write after the fact. Pointing at the
    evidence by content, and naming the author, is what makes the decision
    auditable.

    Attributes:
        text: Human-readable explanation of the decision.
        evidence_refs: What the decision rests on. A bare observation or
            analysis ID is pinned to a hash of its content when the
            rationale is recorded (``"OBS-001@sha256:..."``), so later edits
            to the evidence are detectable. Anything outside the graph must
            carry a scheme, e.g. ``"doi:..."`` or ``"sha256:..."``.
        authored_by: Identity of the person or agent who wrote it. Compared
            with ``Observation.recorded_by`` to surface self-attestation.
        fault: For a refuted prediction whose hypotheses and assumptions all
            stand: what was wrong instead, ``DERIVATION`` or ``TEST``. The
            text has to say why.
    """
    text: str
    evidence_refs: list[str] = field(default_factory=list)
    authored_by: str | None = None
    fault: Fault | None = field(default=None, metadata=IF_GIVEN)


@dataclass
class EarlierReview:
    """A review as version 0.3 kept it, with the prediction. ``Review`` took its place.

    Attributes:
        by: Who reviewed it.
        agrees: Whether they agree with the verdict.
        date: When.
        verdict: A hash of the verdict as it was reviewed.
        note: Why, in their own words.
    """
    by: str
    agrees: bool
    date: date
    verdict: str
    note: str | None = None


@dataclass
class Hypothesis:
    """An atomic, falsifiable assertion in the epistemic graph.

    Hypotheses are the fundamental building blocks of the knowledge graph.
    They form a directed acyclic graph via ``depends_on``, where derived
    hypotheses reference the foundational hypotheses they rest upon.

    The EpistemicGraph maintains bidirectional links between hypotheses and
    their assumptions (``Assumption.used_in_hypotheses``) and analyses
    (``Analysis.hypotheses_covered``). These backlinks are updated
    automatically during registration and updates. Callers should
    never modify them directly.

    Attributes:
        id: Unique identifier for this hypothesis (e.g. ``"H-runoff-feeds-algae"``).
        statement: The human-readable text of the assertion.
        type: Structural role. ``FOUNDATIONAL`` (axiomatic base) or
            ``DERIVED`` (depends on other hypotheses). Defaults to
            ``DERIVED``; can be inferred from ``depends_on``.
        scope: Applicability scope, e.g. ``"global"`` or
            ``"domain-specific"``. Defaults to ``"global"``.
        refutation_criteria: Description of what evidence would refute
            this hypothesis. Optional at registration to support early-stage
            or exploratory workflows; should be filled in as the hypothesis
            matures.
        status: Lifecycle state. ``ACTIVE``, ``REVISED``, ``RETRACTED``,
            or ``DEFERRED``.
        category: Whether the hypothesis is ``QUANTITATIVE`` (quantitative) or
            ``QUALITATIVE`` (conceptual/structural).
        assumptions: IDs of assumptions this hypothesis depends on. Bidirectional
            with ``Assumption.used_in_hypotheses``.
        depends_on: IDs of other hypotheses this hypothesis is derived from. Forms a
            DAG enforced by the graph's cycle-detection logic.
        analyses: IDs of analyses linked to this hypothesis. Bidirectional with
            ``Analysis.hypotheses_covered``.
        objectives: IDs of objectives that motivate this hypothesis. Bidirectional
            with ``Objective.motivates_hypotheses``.
        observations: IDs of observations that motivated or are relevant to
            this hypothesis. Soft navigational link. Scrubbed on
            observation removal.
        parameter_constraints: Annotation map ``{ParameterId: constraint_str}``
            where the constraint string is human-readable (e.g. ``"< 0.05"``.
            Episteme does not evaluate these. It surfaces them when a
            referenced parameter changes.
        superseded_by: ID of the hypothesis that replaced this one when
            status is ``REVISED`` or ``RETRACTED``. Enables provenance
            chain reconstruction.
        source: Provenance string. DOI, arXiv ID, URL, citation, or
            ``"derived from ..."``.
        notes: Free-form notes for the researcher.
        created: Date the hypothesis was first recorded.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns (e.g. ``"phase:2"``, ``"domain:chemistry"``).
    """
    id: HypothesisId
    statement: str
    type: HypothesisType = HypothesisType.DERIVED
    scope: str = "global"
    refutation_criteria: str | None = None
    status: HypothesisStatus = HypothesisStatus.ACTIVE
    category: HypothesisCategory = HypothesisCategory.QUALITATIVE
    assumptions: set[AssumptionId] = field(default_factory=set)
    depends_on: set[HypothesisId] = field(default_factory=set)
    analyses: set[AnalysisId] = field(default_factory=set)
    objectives: set[ObjectiveId] = field(default_factory=set)
    observations: set[ObservationId] = field(default_factory=set)
    parameter_constraints: dict[ParameterId, str] = field(default_factory=dict)
    superseded_by: HypothesisId | None = None
    source: str | None = None                    # doi:..., arxiv:..., url, citation, or "derived from ..."
    notes: str | None = None
    created: date | None = None
    tags: set[str] = field(default_factory=set)


@dataclass
class Assumption:
    """A premise taken as given within the epistemic graph.

    Assumptions underpin hypotheses and may themselves form presupposition
    chains via ``depends_on``. For example, "the detector is linear"
    depends on "the detector is calibrated." This chain allows
    ``assumption_lineage`` to perform a full transitive closure through
    both hypothesis chains AND assumption chains, ensuring no silent
    dependency is missed.

    Backlinks ``used_in_hypotheses`` and ``tested_by`` are maintained by
    hypothesis and prediction registration operations respectively. They
    are intentionally initialized to empty sets on registration.

    Attributes:
        id: Unique identifier for this assumption (e.g. ``"A-sensors-calibrated"``).
        statement: The human-readable text of the premise.
        type: Whether the assumption is ``EMPIRICAL`` (testable) or
            ``METHODOLOGICAL`` (a modeling/procedural choice).
        scope: Applicability scope, e.g. ``"global"`` or ``"domain-specific"``.
        criticality: How load-bearing this assumption is. ``LOW``,
            ``MODERATE``, ``HIGH``, or ``LOAD_BEARING``. Defaults to
            ``MODERATE``. Researchers should explicitly upgrade assumptions
            that are single points of failure.
        status: Lifecycle state. ``ACTIVE``, ``QUESTIONED``, ``FALSIFIED``,
            or ``RETIRED``. Defaults to ``ACTIVE``.
        falsifiable_consequence: A description of what evidence would
            falsify this assumption. Required for empirical assumptions
            to pass coverage validation.
        used_in_hypotheses: IDs of hypotheses that reference this assumption.
            Backlink maintained by hypothesis operations. Not set by callers.
        depends_on: IDs of other assumptions this one presupposes.
            Forms a DAG enforced by the graph's cycle-detection logic.
        tested_by: IDs of predictions explicitly designed to test this
            assumption. Backlink maintained by prediction operations.
        source: Provenance string. DOI, arXiv ID, URL, or citation.
        notes: Free-form notes for the researcher.
        created: Date the assumption was first recorded.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns.
    """
    id: AssumptionId
    statement: str
    type: AssumptionType
    scope: str = "global"
    criticality: Criticality = Criticality.MODERATE
    status: AssumptionStatus = AssumptionStatus.ACTIVE
    falsifiable_consequence: str | None = None
    used_in_hypotheses: set[HypothesisId] = field(default_factory=set, metadata=BACKLINK)
    depends_on: set[AssumptionId] = field(default_factory=set)
    tested_by: set[PredictionId] = field(default_factory=set, metadata=BACKLINK)
    source: str | None = None                    # doi:..., arxiv:..., url, citation, or "derived from ..."
    notes: str | None = None
    created: date | None = None
    tags: set[str] = field(default_factory=set)


@dataclass
class Prediction:
    r"""A testable consequence of one or more hypotheses.

    Predictions are the empirical interface between the epistemic graph
    and the real world. Each prediction derives from a set of hypotheses
    (``hypothesis_ids``), carries a confidence tier and evidence
    classification, and tracks lifecycle status as evidence accumulates.

    Key semantic distinctions:

    - ``hypothesis_ids``: The hypotheses that jointly imply this prediction (the
      logical derivation chain). Most non-trivial predictions require
      multiple hypotheses. No backlink exists on Hypothesis. The graph validates
      existence only.
    - ``tests_assumptions``: Assumptions this prediction was explicitly
      designed to test. Its outcome bears on whether those assumptions
      hold. Bidirectional with ``Assumption.tested_by``.
    - ``conditional_on``: Assumptions this prediction is conditioned on:
      it is valid only if these assumptions hold. Unlike
      ``tests_assumptions``, these are taken as given. A prediction
      cannot both test and condition on the same assumption.
    - ``derivation``: Prose explaining *why* ``hypothesis_ids`` imply this
      prediction (the logical reasoning). Distinct from ``specification``
      (the formula or relationship being tested).

    Attributes:
        id: Unique identifier (e.g. ``"P-oxygen-below-5"``).
        observable: What is being measured or observed.
        predicted: What is predicted, in a form a verdict can be checked
            against: a number (with ``predicted_uncertainty``), true or false,
            or a range such as ``{"below": 0.03}``, ``{"at_least": 0.8}`` or
            ``{"between": [0.1, 0.2]}`` (``below``/``above`` leave the bound
            out, ``at_most``/``at_least`` take it in). Text such as
            ``"< 0.03"`` or ``"0.15 ± 0.01"`` is read into these forms. Other
            text is kept, but no verdict can be checked against it.
        status: Lifecycle state. ``PENDING``, ``CONFIRMED``, ``STRESSED``,
            ``REFUTED``, ``NOT_YET_TESTABLE``, or ``SUPERSEDED``.
            Defaults to ``PENDING``.
        tier: Confidence classification. ``FULLY_SPECIFIED``,
            ``CONDITIONAL``, or ``FIT_CHECK``. Defaults to
            ``FULLY_SPECIFIED``.
        evidence_kind: Whether it was made before anyone knew the outcome
            (``NOVEL_PREDICTION``), after (``RETRODICTION``), or from a model
            that was fitted to the outcome (``FIT_CONSISTENCY``). Agents have
            to say which.
        measurement_regime: Evidence form. ``MEASURED``, ``BOUND_ONLY``,
            or ``UNMEASURED``. Defaults to ``MEASURED``.
        specification: The formula or relationship being tested (the "what").
        derivation: Why ``hypothesis_ids`` jointly imply this prediction (the "why").
        hypothesis_ids: IDs of hypotheses forming the derivation chain.
        tests_assumptions: IDs of assumptions under active test.
        independence_group: Optional group ID. Bidirectional with
            ``IndependenceGroup.member_predictions``.
        correlation_tags: Free-form tags marking potential correlations.
        observed: The observed value, required once adjudicated with
            ``MEASURED`` regime.
        observed_bound: The observed bound, required once adjudicated with
            ``BOUND_ONLY`` regime.
        free_params: Number of free parameters. Must be 0 for
            ``FULLY_SPECIFIED`` tier.
        conditional_on: IDs of assumptions taken as given for validity.
        refutation_criteria: Description of what evidence would refute this prediction.
        stress_criteria: Description of what evidence would move this
            prediction from CONFIRMED to STRESSED. The threshold for
            tension without full refutation. Together with ``refutation_criteria``,
            this makes the adjudication boundaries explicit and auditable.
        analyses: IDs of analyses whose results bear on this prediction.
            Existence-validated on registration and update. The reverse
            navigational link is ``Analysis.hypotheses_covered`` (via the
            shared hypothesis chain); there is no automatic backlink on
            ``Analysis`` itself.
        observations: IDs of observations that bear on this prediction.
            Backlink maintained by observation operations. Not set by
            callers.
        benchmark_source: Reference to the benchmark data source.
        source: Provenance string. DOI, arXiv ID, URL, or citation.
        notes: Free-form notes for the researcher.
        created: Date the prediction was first recorded.
        supersedes: ID of the prediction this one refines or replaces.
            Enables iteration chains for engineering optimisation workflows.
        predicted_uncertainty: Tolerance or uncertainty on the predicted
            value, same type as ``predicted``. For example,
            ``predicted=1.5, predicted_uncertainty=0.2`` represents
            $1.5 \pm 0.2$.
        observed_uncertainty: Uncertainty on the distilled ``observed``
            value, same type as ``observed``. Complements
            ``predicted_uncertainty`` so the adjudication comparison
            is symmetric: $\hat{y} \pm \delta_\text{pred}$ vs
            $y \pm \delta_\text{obs}$.
        adjudication_rationale: Structured record of *why* the prediction
            was adjudicated to its current status (CONFIRMED, STRESSED,
            REFUTED or INCONCLUSIVE). Distinct from ``refutation_criteria`` (threshold)
            and ``stress_criteria`` (threshold). This records the actual
            reasoning, the evidence, and who made the call.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns.
        terms_at_evidence: What the prediction said when its first evidence
            arrived: the claim, the criteria, and what they rest on. Compared
            with the current fields to show what was changed afterwards.
        grounds: What each of its hypotheses said, and which assumptions it
            made, when the prediction was first decided: ``statement`` and
            ``assumptions`` by hypothesis ID. Shows whether a hypothesis was
            changed once it was known how its test came out.
        withdrawn_observations: IDs of observations that bore on this
            prediction, and have since been removed or unlinked.
        sequence: Place in the order in which predictions and observations
            were registered. Shows whether a prediction came before the
            observation it is judged by.
        review: A review from before they were records of their own.
    """
    id: PredictionId
    observable: str
    predicted: Any                               # the predicted value/outcome
    status: PredictionStatus = PredictionStatus.PENDING
    tier: ConfidenceTier = ConfidenceTier.FULLY_SPECIFIED
    evidence_kind: EvidenceKind = EvidenceKind.NOVEL_PREDICTION
    measurement_regime: MeasurementRegime = MeasurementRegime.MEASURED
    specification: str | None = None             # formula/relationship being tested (the "what")
    derivation: str | None = None                # why hypothesis_ids jointly imply this prediction (the "why")
    hypothesis_ids: set[HypothesisId] = field(default_factory=set)
    tests_assumptions: set[AssumptionId] = field(default_factory=set)
    analyses: set[AnalysisId] = field(default_factory=set)
    independence_group: IndependenceGroupId | None = None
    correlation_tags: set[str] = field(default_factory=set)
    observed: Any = None
    observed_bound: Any = None
    free_params: int = 0
    conditional_on: set[AssumptionId] = field(default_factory=set)
    refutation_criteria: str | None = None
    stress_criteria: str | None = None
    observations: set[ObservationId] = field(default_factory=set, metadata=BACKLINK)
    benchmark_source: str | None = None
    source: str | None = None                    # doi:..., arxiv:..., url, citation, or "derived from ..."
    notes: str | None = None
    created: date | None = None
    supersedes: PredictionId | None = None
    predicted_uncertainty: Any = None
    observed_uncertainty: Any = None
    adjudication_rationale: AdjudicationRationale | None = None
    tags: set[str] = field(default_factory=set)
    terms_at_evidence: dict[str, Any] | None = field(
        default=None, metadata={"managed_by": "the graph, when the first evidence arrives"},
    )
    grounds: dict[str, Any] = field(
        default_factory=dict, metadata={"managed_by": "the graph, when a prediction is decided"},
    )
    withdrawn_observations: set[str] = field(default_factory=set, metadata=BACKLINK)
    sequence: int | None = field(default=None, metadata=SEQUENCE)
    review: EarlierReview | None = field(default=None, metadata=PAST)


@dataclass
class IndependenceGroup:
    """A group of predictions sharing a common derivation chain.

    Independence groups allow the system to reason about which
    predictions are genuinely independent pieces of evidence versus
    which share common logical roots. Two groups must be documented
    as separate via a ``PairwiseSeparation`` record once both contain
    predictions about the same hypothesis.

    ``member_predictions`` is a backlink maintained by prediction
    registration/update. Callers should not set it directly.

    Attributes:
        id: Unique identifier (e.g. ``"IG-lake-samples"``).
        label: Human-readable name for the group.
        hypothesis_lineage: IDs of hypotheses in the common derivation chain.
            Caller-maintained annotation. The kernel validates existence
            only, not semantic completeness.
        assumption_lineage: IDs of assumptions in the common chain.
            Caller-maintained annotation. Existence-validated only.
        member_predictions: IDs of predictions assigned to this group.
            Backlink maintained by prediction operations.
        measurement_regime: Optional regime shared by all members.
        notes: Free-form notes for the researcher.
    """
    id: IndependenceGroupId
    label: str
    hypothesis_lineage: set[HypothesisId] = field(default_factory=set)
    assumption_lineage: set[AssumptionId] = field(default_factory=set)
    member_predictions: set[PredictionId] = field(default_factory=set, metadata=BACKLINK)
    measurement_regime: MeasurementRegime | None = None
    notes: str | None = None


@dataclass
class PairwiseSeparation:
    """Documents why two independence groups are genuinely separate.

    Required once both groups have predictions about the same hypothesis.
    Without this record, validation reports a CRITICAL finding for the
    missing separation basis.

    Attributes:
        id: Unique identifier (e.g. ``"PS-lake-and-lab"``).
        group_a: ID of the first independence group.
        group_b: ID of the second independence group. Must differ
            from ``group_a``.
        basis: Prose explanation of why the two groups provide
            genuinely independent evidence.
        others: IDs of more groups, if the same explanation holds for them:
            every group named here is then separate from every other one.
    """
    id: PairwiseSeparationId
    group_a: IndependenceGroupId
    group_b: IndependenceGroupId
    basis: str
    others: set[IndependenceGroupId] = field(default_factory=set)

    @property
    def groups(self) -> set[IndependenceGroupId]:
        """All the groups that are separate from each other."""
        return {self.group_a, self.group_b, *self.others}


@dataclass
class Review:
    """What someone else makes of a verdict, a hypothesis, an assumption or a discovery.

    A verdict can be agreed with or objected to. The review is of the verdict
    as it was, and no longer counts once that changes. Anything else can only
    be objected to, since agreeing with it proves nothing. An objection stays
    open until whoever raised it withdraws it, the verdict is another one, or
    what it is about is given up.

    Attributes:
        id: Unique identifier (e.g. ``"R-P-oxygen-below-5"``).
        agrees: Whether they agree.
        note: Why, in their own words. Required to disagree.
        prediction: ID of the prediction whose verdict it is about.
        hypothesis: ID of the hypothesis it is about.
        assumption: ID of the assumption it is about.
        discovery: ID of the discovery it is about. Exactly one of these four
            is given.
        found: What they got when they checked it themselves, such as by
            running it again, as a value to compare with ``observed``. Leave it
            out if they only read it.
        status: ``STANDING``, or ``WITHDRAWN`` by the one who gave it.
        reply: What whoever it concerns has to say to it. Does not close it.
        by: Who gave it. For a verdict, someone other than whoever decided it
            or recorded the evidence it cites.
        replied_by: Who replied.
        date: When.
        verdict: A hash of the verdict that was reviewed.
        verdict_status: What that verdict was, e.g. ``"confirmed"``.
    """
    id: ReviewId
    agrees: bool
    note: str | None = None
    prediction: PredictionId | None = None
    hypothesis: HypothesisId | None = None
    assumption: AssumptionId | None = None
    discovery: DiscoveryId | None = None
    found: Any = None
    status: ReviewStatus = ReviewStatus.STANDING
    reply: str | None = None
    by: str | None = field(default=None, metadata=GIVEN)
    replied_by: str | None = field(default=None, metadata=GIVEN)
    date: date | None = field(default=None, metadata=GIVEN)
    verdict: str | None = field(default=None, metadata=GIVEN)
    verdict_status: str | None = field(default=None, metadata=GIVEN)


@dataclass
class Acceptance:
    """Records that a finding was looked at and accepted as it is, and why.

    An accepted finding is no longer counted as open. That holds for as long
    as the check says the same, word for word, about the same entity. Removing
    the entity removes the acceptance. A CRITICAL finding cannot be accepted,
    only resolved.

    Attributes:
        id: Unique identifier (e.g. ``"AC-oxygen-below-5"``).
        source: What the finding is about, e.g. ``"predictions/P-001"``.
        finding: What it says, word for word.
        reason: Why it is all right as it is.
        accepted_by: Who decided that. Filled in from the session's agent_id.
        created: When. Defaults to today.
    """
    id: AcceptanceId
    source: str
    finding: str
    reason: str
    accepted_by: str | None = None
    created: date | None = None


@dataclass
class Analysis:
    """A piece of analytical work whose results feed back into the epistemic graph.

    Episteme does not run analyses. The researcher runs them using their
    preferred tools (SageMath, Python, R, Jupyter, etc.) and records the
    result via ``client.record_analysis_result`` or, together with the
    observation it produced, ``client.record_run``.

    ``path`` and ``command`` are provenance pointers: they tell the researcher
    (or agent) where the code lives and how to run it. Episteme never invokes
    them. The most recently recorded result stores its git SHA directly on the
    analysis, giving a clear provenance chain: path + SHA + recorded value.

    ``uses_parameters`` enables staleness detection. Recording a result also
    records the parameter values it was computed with, so a later change to
    any of them marks the analysis (and the predictions downstream) stale.

    ``hypotheses_covered`` is a backlink maintained by hypothesis operations. It
    starts empty on registration and is populated when hypotheses reference
    this analysis.

    Attributes:
        id: Unique identifier (e.g. ``"AN-mean-oxygen"``).
        command: Shell command to invoke the analysis (documentation only).
        path: File path relative to the workspace root.
        hypotheses_covered: IDs of hypotheses linked to this analysis. Backlink
            maintained by hypothesis operations. Not set by callers.
        uses_parameters: IDs of parameters this analysis depends on.
            Bidirectional with ``Parameter.used_in_analyses``.
        notes: Free-form notes for the researcher.
        last_result: The recorded output value from the most recent run.
        last_result_sha: Which version of the code gave it: the git commit, or
            a hash of the file.
        last_result_date: Date when the result was recorded.
        last_result_parameters: The value, unit, and uncertainty each
            parameter had when the result was recorded. Written by the graph.
    """
    id: AnalysisId
    command: str | None = None                   # how to invoke it (documentation)
    path: str | None = None                      # path to the file, relative to workspace root
    hypotheses_covered: set[HypothesisId] = field(default_factory=set, metadata=BACKLINK)
    uses_parameters: set[ParameterId] = field(default_factory=set)
    notes: str | None = None
    # Result fields. Populated by record_analysis_result once the researcher
    # runs the analysis and records the output.
    last_result: Any = None                      # the recorded output value
    last_result_sha: str | None = None           # git SHA of the code at run time
    last_result_date: date | None = None         # date the result was recorded
    # Keyed by plain text, not ParameterId: this is a record, not a live link.
    last_result_parameters: dict[str, Any] = field(
        default_factory=dict,
        metadata={"managed_by": "the graph, when a result is recorded"},
    )


@dataclass
class Objective:
    """A research objective that motivates and organises hypotheses.

    Objectives unify explanatory frameworks (traditional theories),
    goal-directed research ("achieve X"), and exploratory investigations
    ("understand domain Y") under a single entity. The ``kind`` field
    distinguishes these roles.

    Hypotheses declare which objectives motivate them via
    ``Hypothesis.objectives``, and this entity's ``motivates_hypotheses``
    backlink is maintained automatically by the graph. This makes the
    relationship structural: when an objective is abandoned, the system
    can answer "which hypotheses lose their motivation?"

    ``related_predictions`` and ``related_dead_ends`` / ``related_discoveries``
    are soft navigational links. Scrubbed on removal of the referenced entity.

    Attributes:
        id: Unique identifier (e.g. ``"OBJ-why-fish-vanish"``).
        title: Human-readable name for the objective.
        kind: The type of objective. ``EXPLANATORY``, ``GOAL``, or
            ``EXPLORATORY``.
        status: Lifecycle state. ``ACTIVE``, ``REFINED``, ``ABANDONED``,
            ``SUPERSEDED``, ``ACHIEVED``, ``INFEASIBLE``, or ``DEFERRED``.
        success_criteria: What counts as achieving this objective.
            Required for ``GOAL`` kind; optional for others.
        summary: Optional prose description of the objective.
        motivates_hypotheses: IDs of hypotheses this objective motivates.
            Backlink maintained by hypothesis operations. Not set by callers.
        related_predictions: IDs of predictions this objective generates.
            Soft navigational link. Scrubbed on prediction removal.
        related_dead_ends: IDs of dead ends that represent failed
            approaches toward this objective. Soft navigational link.
        related_discoveries: IDs of discoveries made while pursuing
            this objective. Soft navigational link.
        related_observations: IDs of observations gathered under this
            objective. Supports exploratory and inductive workflows
            where data collection precedes hypothesis formation.
            Soft navigational link. Scrubbed on observation removal.
        source: Provenance string. DOI, arXiv ID, URL, or citation.
        superseded_by: ID of the objective that replaced this one when
            status is ``SUPERSEDED``. Enables provenance chain
            reconstruction.
        notes: Free-form notes for the researcher.
        created: Date the objective was first recorded.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns.
    """
    id: ObjectiveId
    title: str
    kind: ObjectiveKind
    status: ObjectiveStatus = ObjectiveStatus.ACTIVE
    success_criteria: str | None = None          # what counts as achieved
    summary: str | None = None
    motivates_hypotheses: set[HypothesisId] = field(default_factory=set, metadata=BACKLINK)
    related_predictions: set[PredictionId] = field(default_factory=set)
    related_dead_ends: set[DeadEndId] = field(default_factory=set)
    related_discoveries: set[DiscoveryId] = field(default_factory=set)
    related_observations: set[ObservationId] = field(default_factory=set)
    source: str | None = None                    # doi:..., arxiv:..., url, citation
    superseded_by: ObjectiveId | None = None
    notes: str | None = None
    created: date | None = None
    tags: set[str] = field(default_factory=set)


@dataclass
class Discovery:
    """A significant finding during research.

    Discoveries capture noteworthy results, breakthroughs, or
    observations that may drive new hypotheses or predictions. They
    are leaf entities with soft navigational links to hypotheses and
    predictions that are automatically scrubbed on removal.

    Attributes:
        id: Unique identifier (e.g. ``"D-algae-use-up-oxygen"``).
        title: Human-readable name for the discovery.
        date: When the discovery was made or recorded. Today, unless given.
        summary: Prose description of what was found.
        impact: Description of the discovery's significance.
        status: Progress state. ``NEW``, ``INTEGRATED``, or ``ARCHIVED``.
        related_hypotheses: IDs of hypotheses connected to this discovery.
            Soft navigational link. Scrubbed on hypothesis removal.
        related_predictions: IDs of predictions connected to this discovery.
            Soft navigational link. Scrubbed on prediction removal.
        references: List of external reference strings (DOIs, URLs, etc.).
        source: Primary provenance string.
        notes: Free-form notes for the researcher.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns.
    """
    id: DiscoveryId
    title: str
    date: date = field(metadata=TODAY)
    summary: str
    impact: str
    status: DiscoveryStatus = DiscoveryStatus.NEW
    related_hypotheses: set[HypothesisId] = field(default_factory=set)
    related_predictions: set[PredictionId] = field(default_factory=set)
    references: list[str] = field(default_factory=list)
    source: str | None = None                    # doi:..., arxiv:..., url, citation
    notes: str | None = None
    tags: set[str] = field(default_factory=set)


@dataclass
class DeadEnd:
    """A known dead end or abandoned direction.

    Records what was tried and why it didn't work. Dead ends are
    valuable negative results that constrain the hypothesis space
    and prevent future researchers from repeating failed approaches.
    They are leaf entities with soft navigational links.

    Attributes:
        id: Unique identifier (e.g. ``"DE-counting-eggs"``).
        title: Human-readable name for the dead end.
        description: Detailed explanation of what was tried and why
            it failed.
        status: State. ``ACTIVE`` (unresolved), ``RESOLVED`` (addressed),
            or ``ARCHIVED`` (historical only).
        related_predictions: IDs of predictions connected to this dead end.
            Soft navigational link. Scrubbed on prediction removal.
        related_hypotheses: IDs of hypotheses connected to this dead end.
            Soft navigational link. Scrubbed on hypothesis removal.
        references: List of external reference strings.
        source: Provenance string. DOI, arXiv ID, URL, or analysis reference.
        notes: Free-form notes for the researcher.
        created: Date the dead end was first recorded.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns.
    """
    id: DeadEndId
    title: str
    description: str
    status: DeadEndStatus = DeadEndStatus.ACTIVE
    related_predictions: set[PredictionId] = field(default_factory=set)
    related_hypotheses: set[HypothesisId] = field(default_factory=set)
    references: list[str] = field(default_factory=list)
    source: str | None = None                    # doi:..., arxiv:..., url, or analysis reference
    notes: str | None = None
    created: date | None = None
    tags: set[str] = field(default_factory=set)


@dataclass
class Parameter:
    """A physical or mathematical constant referenced by analyses.

    Parameters keep constants out of scripts and in a single
    version-controlled location.

    ``used_in_analyses`` is a backlink to ``Analysis.uses_parameters``
    maintained automatically by the EpistemicGraph when analyses are
    registered. It enables staleness detection: when this parameter
    changes, validation surfaces all analyses (and linked predictions)
    that need to be re-run.

    Attributes:
        id: Unique identifier (e.g. ``"PAR-oxygen-limit"``).
        name: Human-readable name for the parameter.
        value: The parameter value. Numeric, string, or structured.
        unit: SI or domain unit string (human-readable), or ``None``.
        uncertainty: Absolute uncertainty, same type as ``value``.
        source: Citation or derivation note.
        used_in_analyses: IDs of analyses that depend on this parameter.
            Backlink maintained by analysis operations. Not set by
            callers.
        last_modified: Date when the parameter value was last changed.
            Stamped by the gateway when an update changes the value without
            giving a date.
        notes: Free-form notes for the researcher.
    """
    id: ParameterId
    name: str
    value: Any                          # numeric, string, or structured
    unit: str | None = None             # SI or domain unit, human-readable
    uncertainty: Any = None             # absolute uncertainty, same type as value
    source: str | None = None           # citation or derivation note
    used_in_analyses: set[AnalysisId] = field(default_factory=set, metadata=BACKLINK)
    last_modified: date | None = None   # when the value was last changed
    notes: str | None = None


@dataclass
class Experiment:
    """A physical experiment designed to generate empirical evidence.

    Experiments are the physical-world counterpart to ``Analysis`` entities.
    Where ``Analysis`` represents deterministic computational work
    (reproducible by checking out a git SHA and re-running a script),
    an ``Experiment`` is a physical event: it produces new ``Observation``
    entities and cannot be identically re-run.

    The lifecycle moves from ``PLANNED`` (intent recorded) through
    ``RUNNING`` to ``COMPLETE`` or ``ABANDONED``. Registering a
    ``PLANNED`` experiment lets AI agents and researchers express intent
    before execution, enabling queries like "what experiments are planned
    to test H-007?"

    ``observations`` is a backlink maintained automatically when
    ``Observation`` entities are registered with this experiment's ID.
    Callers should not set it directly.

    ``predictions_tested`` and ``assumptions_tested`` are structural
    forward links declaring design intent. They are existence-validated
    on registration but carry no automatic backlink — the same pattern
    as ``Prediction.hypothesis_ids``.

    Attributes:
        id: Unique identifier (e.g. ``"EXP-summer-sampling"``).
        title: Human-readable name for this experiment.
        status: Lifecycle state. ``PLANNED``, ``RUNNING``, ``COMPLETE``,
            or ``ABANDONED``.
        protocol: What is being done and how to replicate it. Describes
            equipment, procedure, and conditions in enough detail that
            another researcher could reproduce the run.
        predictions_tested: IDs of predictions this experiment was
            designed to test. Structural forward link; existence-validated.
        assumptions_tested: IDs of assumptions this experiment was
            designed to probe. Structural forward link; existence-validated.
        observations: IDs of observations generated by this experiment.
            Backlink maintained by observation registration. Not set by
            callers.
        instrument: The primary instrument, apparatus, or tool used.
        conditions: Environmental or experimental conditions (temperature,
            pressure, reagent concentrations, etc.).
        date: Date the experiment was run or completed.
        replicate_of: ID of the experiment this run replicates. When set,
            the referenced experiment must already exist in the graph at
            registration time. ``None`` for original (non-replicate) runs.
        source: Lab notebook reference, DOI, protocol document URI, or
            any other primary provenance pointer.
        notes: Free-form notes for the researcher.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns.
    """
    id: ExperimentId
    title: str
    status: ExperimentStatus = ExperimentStatus.PLANNED
    protocol: str | None = None             # what was done / how to replicate
    predictions_tested: set[PredictionId] = field(default_factory=set)
    assumptions_tested: set[AssumptionId] = field(default_factory=set)
    observations: set[ObservationId] = field(default_factory=set, metadata=BACKLINK)
    replicate_of: ExperimentId | None = None  # ID of the experiment this replicates
    instrument: str | None = None
    conditions: str | None = None           # environmental / experimental conditions
    date: date | None = None
    source: str | None = None               # lab notebook ref, DOI, protocol doc
    notes: str | None = None
    tags: set[str] = field(default_factory=set)


@dataclass
class Observation:
    r"""A recorded empirical observation or measurement.

    Observations capture raw empirical data that may exist before any
    prediction or hypothesis is formulated. This supports inductive and
    exploratory workflows where observation precedes hypothesis
    formation, a common pattern in real science that the
    hypothetico-deductive model alone cannot capture.

    Observations can optionally be linked to predictions they bear on:
    ``predictions`` is a forward structural link, and ``Prediction.observations``
    is the auto-maintained backlink.

    An observation without any linked predictions represents an
    exploratory finding that has not yet been connected to the
    reasoning chain. The researcher (or agent) may later formulate
    hypotheses and predictions that reference it.

    Attributes:
        id: Unique identifier (e.g. ``"OBS-oxygen-august"``).
        description: What was observed, in human-readable prose.
        value: The observed/measured value (numeric, string, or
            structured). Do not make one up for a source that gives none: say
            in ``source_read`` how far you read it, and leave this out.
        date: When the observation was made or recorded. Today, unless given.
        status: Lifecycle state ``PRELIMINARY``, ``VALIDATED``,
            ``DISPUTED``, or ``RETRACTED``.
        uncertainty: Statistical (random) measurement uncertainty, i.e.
            precision. Same type as ``value``. For example,
            ``value=1.23, uncertainty=0.05`` represents
            $1.23 \pm 0.05_\text{stat}$. A range is met only if it holds the
            value together with this uncertainty, so make it as wide as you
            want to be sure: one standard error, or half of a 95% interval.
        systematic_uncertainty: Systematic measurement uncertainty, i.e.
            accuracy/bias. Same type as ``value``. When both are
            present the total error budget is
            $\sigma_\text{total}^2 = \sigma_\text{stat}^2 + \sigma_\text{sys}^2$.
            When only ``uncertainty`` is set it is treated as the total.
        methodology: How the observation was made. Experimental
            protocol, instrument, data pipeline, etc.
        predictions: IDs of predictions this observation bears on.
            Bidirectional with ``Prediction.observations``.
        related_hypotheses: IDs of hypotheses this observation is relevant to.
            Soft navigational link scrubbed on hypothesis removal.
        related_assumptions: IDs of assumptions this observation is
            relevant to. Soft navigational link scrubbed on assumption
            removal.
        experiment: ID of the experiment that produced this observation.
            Structural link to the parent ``Experiment``. Bidirectional with
            ``Experiment.observations``. ``None`` for observations not
            produced by a registered experiment (e.g. literature values,
            exploratory data).
        recorded_by: Identity of the person or agent who registered this
            observation. Filled in from the session's ``agent_id``.
        source: Provenance string DOI, arXiv ID, URL, lab notebook ref.
        source_read: How far that source was read, if this is what it says:
            ``FULL``, ``PART``, ``ABSTRACT``, or ``SECONDHAND`` if it is only
            known from others.
        notes: Free-form notes for the researcher.
        tags: Free-form labels for filtering, grouping, or cross-cutting
            concerns.
        sequence: Place in the order in which predictions and observations
            were registered.
    """
    id: ObservationId
    description: str
    value: Any = field(metadata=UNLESS_READ)
    date: date = field(metadata=TODAY)
    status: ObservationStatus = ObservationStatus.PRELIMINARY
    uncertainty: Any = None
    systematic_uncertainty: Any = None
    methodology: str | None = None
    experiment: ExperimentId | None = None  # experiment that produced this observation
    predictions: set[PredictionId] = field(default_factory=set)
    related_hypotheses: set[HypothesisId] = field(default_factory=set)
    related_assumptions: set[AssumptionId] = field(default_factory=set)
    source: str | None = None
    source_read: SourceRead | None = None
    notes: str | None = None
    tags: set[str] = field(default_factory=set)
    recorded_by: str | None = None
    sequence: int | None = field(default=None, metadata=SEQUENCE)


