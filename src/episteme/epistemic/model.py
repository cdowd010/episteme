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
        text: The reasons, in words.
        evidence_refs: IDs of the observations and analyses it rests on, also
            of those that speak against it. Each is kept with a hash of what it
            said (``"OBS-001@sha256:..."``), so that later changes show.
            Anything outside the record needs a scheme, such as ``"doi:..."``.
        authored_by: Who decided. Filled in from the session's ``agent_id``.
        fault: What was wrong, if the prediction is refuted and its hypotheses
            and assumptions all stand: ``derivation`` if it did not follow from
            them, ``test`` if the test could not have shown it. The text has to
            say why.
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
    """A claim that evidence could refute.

    Hypotheses are the fundamental building blocks of the knowledge graph.
    They form a directed acyclic graph via ``depends_on``, where derived
    hypotheses reference the foundational hypotheses they rest upon.

    The EpistemicGraph maintains bidirectional links between hypotheses and
    their assumptions (``Assumption.used_in_hypotheses``) and analyses
    (``Analysis.hypotheses_covered``). These backlinks are updated
    automatically during registration and updates. Callers should
    never modify them directly.

    Attributes:
        id: Its name, such as ``"H-runoff-feeds-algae"``.
        statement: The claim, in words that can be understood on their own.
        type: ``foundational`` if it rests on no other hypothesis, ``derived``
            if it does.
        scope: Where it applies, such as ``"shallow lakes"``.
        refutation_criteria: What evidence would refute it. Say so before it is
            tested.
        status: ``revised`` if a better version took its place, ``retracted``
            if it is wrong, ``deferred`` if it is put off.
        category: ``quantitative`` if it says how much, and an analysis can
            check that. ``qualitative`` otherwise.
        assumptions: IDs of the assumptions it rests on.
        depends_on: IDs of the hypotheses it is derived from.
        analyses: IDs of the analyses that bear on it.
        objectives: IDs of the objectives it serves.
        observations: IDs of the observations that gave rise to it, or matter
            to it.
        parameter_constraints: What it demands of parameters, by their ID, such
            as ``{"PAR-oxygen-limit": "< 5"}``. Shown when that parameter
            changes, and not checked.
        superseded_by: ID of the hypothesis that took its place.
        source: Where it comes from: a DOI, arXiv ID, URL or citation.
        notes: Anything else worth knowing.
        created: When it was first recorded. Filled in with today's date.
        tags: Labels to filter by, such as ``"phase:2"``.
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
    """A premise that is taken as given.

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
        id: Its name, such as ``"A-sensors-calibrated"``.
        statement: The premise, in words that can be understood on their own.
        type: ``empirical`` if evidence could show that it is wrong,
            ``methodological`` if it is a choice of method or model.
        scope: Where it applies, such as ``"shallow lakes"``.
        criticality: How much rests on it: ``load_bearing`` if most conclusions
            would fall with it.
        status: ``questioned`` if there is reason to doubt it, ``falsified`` if
            it does not hold, ``retired`` if it no longer matters.
        falsifiable_consequence: What would be seen if it were wrong. An
            empirical assumption needs one.
        used_in_hypotheses: IDs of the hypotheses that rest on it.
        depends_on: IDs of the assumptions it presupposes.
        tested_by: IDs of the predictions that test it.
        source: Where it comes from: a DOI, arXiv ID, URL or citation.
        notes: Anything else worth knowing.
        created: When it was first recorded. Filled in with today's date.
        tags: Labels to filter by, such as ``"phase:2"``.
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
    """What will be observed if one or more hypotheses hold.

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
        id: Its name, such as ``"P-oxygen-below-5"``.
        observable: What is measured or observed, with its unit.
        predicted: What is predicted, in a form a verdict can be checked
            against: a number (with ``predicted_uncertainty``), true or false,
            or a range such as ``{"below": 0.03}``, ``{"at_least": 0.8}`` or
            ``{"between": [0.1, 0.2]}`` (``below`` and ``above`` leave the
            bound out, ``at_most`` and ``at_least`` take it in). Text such as
            ``"< 0.03"`` or ``"0.15 ± 0.01"`` is read into these forms. Other
            text is kept, but no verdict can be checked against it.
        status: The verdict, once there is one: ``inconclusive`` if the
            evidence cannot tell, ``stressed`` if it came out as the
            ``stress_criteria`` describe.
        tier: ``fully_specified`` if nothing in it can be adjusted,
            ``conditional`` if it needs what is in ``conditional_on`` or has
            free parameters, ``fit_check`` if the model was tuned to the same
            data.
        evidence_kind: What was known when it was made: ``novel_prediction`` if
            nobody had seen the outcome, ``retrodiction`` if the data or the
            result was there already, ``fit_consistency`` if something was
            tuned to it.
        measurement_regime: ``measured`` if the outcome is a value,
            ``bound_only`` if it is an upper or lower limit, ``unmeasured`` if
            there is no way to measure it yet.
        specification: The formula or relationship that is tested.
        derivation: Why it follows from its hypotheses.
        hypothesis_ids: IDs of the hypotheses it follows from, all of them
            taken together.
        tests_assumptions: IDs of the assumptions that its outcome puts to the
            test.
        independence_group: ID of the group it belongs to, with others that
            share its derivation or its data.
        correlation_tags: Labels for what may tie it to other predictions.
        observed: The outcome that the verdict goes by. Taken from the evidence
            that the rationale cites, if that gives one value.
        observed_bound: The limit that was found, if the regime is
            ``bound_only``.
        free_params: How many parameters can be adjusted to make it fit. 0 if
            it is ``fully_specified``.
        conditional_on: IDs of the assumptions it takes as given, and does not
            test.
        refutation_criteria: What outcome would refute it. Say so before there
            is evidence.
        stress_criteria: What outcome would be real tension, short of refuting
            it. A ``stressed`` verdict goes by this.
        analyses: IDs of the analyses whose results bear on it.
        observations: IDs of the observations that bear on it.
        benchmark_source: Where the data come from that it is compared with.
        source: Where it comes from: a DOI, arXiv ID, URL or citation.
        notes: Anything else worth knowing.
        created: When it was first recorded. Filled in with today's date.
        supersedes: ID of the prediction that this one replaces.
        predicted_uncertainty: Tolerance on a predicted number: 1.5 with 0.2
            stands for 1.5 ± 0.2.
        observed_uncertainty: Uncertainty of ``observed``. Taken from the
            evidence along with it.
        adjudication_rationale: Why the verdict is what it is, and what it
            rests on.
        tags: Labels to filter by, such as ``"phase:2"``.
        terms_at_evidence: What the prediction said when its first evidence
            arrived: the claim, the criteria, and what they rest on. Compared
            with the current fields to show what was changed afterwards.
        grounds: What each of its hypotheses said, and which assumptions it
            made, when the prediction was first decided: ``statement`` and
            ``assumptions`` by hypothesis ID. Shows whether a hypothesis was
            changed once it was known how its test came out.
        withdrawn_observations: IDs of observations that bore on this
            prediction, and have since been removed or unlinked.
        sequence: Place in the order in which predictions and observations were
            registered. Shows whether a prediction came before the observation
            it is judged by.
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
    """Predictions that share a derivation or a data source, and so count as one line of evidence.

    Independence groups allow the system to reason about which
    predictions are genuinely independent pieces of evidence versus
    which share common logical roots. Two groups must be documented
    as separate via a ``PairwiseSeparation`` record once both contain
    predictions about the same hypothesis.

    ``member_predictions`` is a backlink maintained by prediction
    registration/update. Callers should not set it directly.

    Attributes:
        id: Its name, such as ``"IG-lake-samples"``.
        label: What its members have in common, in a few words.
        hypothesis_lineage: IDs of the hypotheses that all of them follow from.
        assumption_lineage: IDs of the assumptions that all of them rest on.
        member_predictions: IDs of the predictions in it.
        measurement_regime: The regime of all its members, if they share one.
        notes: Anything else worth knowing.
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
    """Says why two independence groups are separate evidence.

    Required once both groups have predictions about the same hypothesis.
    Without this record, validation reports a CRITICAL finding for the
    missing separation basis.

    Attributes:
        id: Its name, such as ``"PS-lake-and-lab"``.
        group_a: ID of the first group.
        group_b: ID of the second group.
        basis: Why the evidence of one does not depend on that of the other.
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
        id: Its name, such as ``"R-P-oxygen-below-5"``.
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
        status: ``withdrawn`` once whoever gave it has taken it back.
        reply: What whoever it concerns has to say to it. Does not close it.
        by: Who gave it. For a verdict, someone other than whoever decided it
            or recorded the evidence it cites.
        replied_by: Who replied.
        date: When.
        verdict: A hash of the verdict that was reviewed.
        verdict_status: What that verdict was, such as ``"confirmed"``.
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
        id: Its name, such as ``"AC-oxygen-below-5"``.
        source: What the finding is about, such as ``"predictions/P-001"``.
        finding: What it says, word for word.
        reason: Why it is all right as it is.
        accepted_by: Who decided that. Filled in from the session's
            ``agent_id``.
        created: When it was first recorded. Filled in with today's date.
    """
    id: AcceptanceId
    source: str
    finding: str
    reason: str
    accepted_by: str | None = None
    created: date | None = None


@dataclass
class Analysis:
    """A script, notebook or calculation that gives results. Episteme does not run it.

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
        id: Its name, such as ``"AN-mean-oxygen"``.
        command: The command that runs it.
        path: Its file, seen from the folder that holds ``episteme.toml``, such
            as ``"scripts/fit.py"``. Which version gave a result is read off it.
        hypotheses_covered: IDs of the hypotheses that name it.
        uses_parameters: IDs of the parameters it uses. If one of them changes,
            its result is stale.
        notes: Anything else worth knowing.
        last_result: What its latest run returned. Written by ``record_run``,
            not by hand.
        last_result_sha: Which version of the code gave it: the git commit, or
            a hash of the file. Written by ``record_run``.
        last_result_date: When that was. Written by ``record_run``.
        last_result_parameters: The value, unit and uncertainty of each
            parameter at that time.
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
    """An aim of the research, which hypotheses serve.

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
        id: Its name, such as ``"OBJ-why-fish-vanish"``.
        title: The aim, in a few words.
        kind: ``explanatory`` to explain something, ``goal`` to achieve
            something, ``exploratory`` to find out what is there.
        status: ``achieved`` if it was reached, ``infeasible`` if it cannot be,
            ``refined`` or ``superseded`` if another version took over,
            ``abandoned`` if it was given up, ``deferred`` if it is put off.
        success_criteria: What counts as reaching it. A ``goal`` needs this.
        summary: More about it.
        motivates_hypotheses: IDs of the hypotheses that serve it.
        related_predictions: IDs of predictions that belong to it.
        related_dead_ends: IDs of dead ends on the way to it.
        related_discoveries: IDs of discoveries made on the way.
        related_observations: IDs of observations made for it, such as before
            there was any hypothesis.
        source: Where it comes from: a DOI, arXiv ID, URL or citation.
        superseded_by: ID of the objective that took its place.
        notes: Anything else worth knowing.
        created: When it was first recorded. Filled in with today's date.
        tags: Labels to filter by, such as ``"phase:2"``.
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
    """Something the research found out.

    Discoveries capture noteworthy results, breakthroughs, or
    observations that may drive new hypotheses or predictions. They
    are leaf entities with soft navigational links to hypotheses and
    predictions that are automatically scrubbed on removal.

    Attributes:
        id: Its name, such as ``"D-algae-use-up-oxygen"``.
        title: What was found, in a sentence that says it.
        date: When it was found.
        summary: What was found, in full, with the numbers.
        impact: What it changes, or what it is good for.
        status: ``integrated`` once hypotheses or predictions take it up,
            ``archived`` if it is only kept for the record.
        related_hypotheses: IDs of the hypotheses it is about.
        related_predictions: IDs of the predictions it rests on.
        references: Other sources: DOIs, URLs and so on.
        source: Where it comes from: a DOI, arXiv ID, URL or citation.
        notes: Anything else worth knowing.
        tags: Labels to filter by, such as ``"phase:2"``.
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
    """Something that was tried and did not work, so that nobody has to try it again.

    Records what was tried and why it didn't work. Dead ends are
    valuable negative results that constrain the hypothesis space
    and prevent future researchers from repeating failed approaches.
    They are leaf entities with soft navigational links.

    Attributes:
        id: Its name, such as ``"DE-counting-eggs"``.
        title: What did not work, in a few words.
        description: What was tried, and why it failed.
        status: ``resolved`` if a way was found after all, ``archived`` if it
            is only kept for the record.
        related_predictions: IDs of the predictions it concerns.
        related_hypotheses: IDs of the hypotheses it concerns.
        references: Other sources: DOIs, URLs and so on.
        source: Where it comes from: a DOI, arXiv ID, URL or citation.
        notes: Anything else worth knowing.
        created: When it was first recorded. Filled in with today's date.
        tags: Labels to filter by, such as ``"phase:2"``.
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
    """A value that analyses use, such as a constant or a threshold.

    Parameters keep constants out of scripts and in a single
    version-controlled location.

    ``used_in_analyses`` is a backlink to ``Analysis.uses_parameters``
    maintained automatically by the EpistemicGraph when analyses are
    registered. It enables staleness detection: when this parameter
    changes, validation surfaces all analyses (and linked predictions)
    that need to be re-run.

    Attributes:
        id: Its name, such as ``"PAR-oxygen-limit"``.
        name: What it is, in a few words.
        value: Its value: a number, text, or several values by name.
        unit: The unit of the value.
        uncertainty: Uncertainty of the value, in the same unit.
        source: Where the value comes from.
        used_in_analyses: IDs of the analyses that use it.
        last_modified: When the value was last changed. Filled in.
        notes: Anything else worth knowing.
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
    """An experiment in the real world, which gives observations.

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
        id: Its name, such as ``"EXP-summer-sampling"``.
        title: What it is, in a few words.
        status: How far it is. Register it as ``planned`` to say beforehand
            what is meant to be done.
        protocol: What is done, in enough detail that someone else could do the
            same.
        predictions_tested: IDs of the predictions it is meant to test.
        assumptions_tested: IDs of the assumptions it is meant to test.
        observations: IDs of the observations it gave.
        instrument: The main instrument or tool.
        conditions: Under what conditions, such as the temperature.
        date: When it was done.
        replicate_of: ID of the experiment that this one repeats.
        source: Where it is documented, such as a lab notebook or a DOI.
        notes: Anything else worth knowing.
        tags: Labels to filter by, such as ``"phase:2"``.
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
    """Something that was observed or measured, or that a source reports.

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
        id: Its name, such as ``"OBS-oxygen-august"``.
        description: What was observed, in words.
        value: What was measured: a number, text, or several values by name. Do
            not make one up for a source that gives none: say in
            ``source_read`` how far you read it, and leave this out.
        date: When it was observed.
        status: ``validated`` once it was checked or repeated, ``disputed`` if
            it is in doubt, ``retracted`` if it is wrong.
        uncertainty: Statistical uncertainty of the value. A range is met only
            if it holds the value together with this, so make it as wide as you
            want to be sure: one standard error, or half of a 95% interval.
        systematic_uncertainty: Uncertainty from the method itself, such as the
            calibration. Kept for the record: verdicts are checked with
            ``uncertainty`` alone.
        methodology: How it was observed: the instrument, the procedure, the
            data it was computed from.
        predictions: IDs of the predictions it bears on, for or against.
        related_hypotheses: IDs of hypotheses it matters to otherwise.
        related_assumptions: IDs of assumptions it matters to.
        experiment: ID of the experiment that gave it.
        recorded_by: Who recorded it. Filled in from the session's
            ``agent_id``.
        source: Where it comes from: a DOI, arXiv ID, URL or lab notebook.
        source_read: How far that source was read, if this is what it says:
            ``secondhand`` if you know it only from others.
        notes: Anything else worth knowing.
        tags: Labels to filter by, such as ``"phase:2"``.
        sequence: Place in the order in which predictions and observations were
            registered.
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


