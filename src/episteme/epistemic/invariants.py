"""Validation rules that span multiple entities.

These require looking at the graph as a whole. Each function is pure:
(EpistemicGraph) -> list[Finding].

Structural invariants (refs exist, no cycles, bidirectional links) live
in graph.py and are enforced at mutation time.

Semantic/coverage invariants live here and are checked on demand. Those on
how predictions were judged are in ``_invariants_adjudication.py``.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from itertools import combinations

from . import _invariants_adjudication
from .criteria import checkable
from .evidence import ADJUDICATED, evidence_drift, in_play, stale_parameters
from .types import (
    AssumptionId,
    AssumptionStatus,
    AssumptionType,
    DiscoveryStatus,
    ExperimentStatus,
    HypothesisCategory,
    HypothesisStatus,
    HypothesisType,
    ConfidenceTier,
    Criticality,
    EvidenceKind,
    Finding,
    HypothesisId,
    MeasurementRegime,
    ObjectiveKind,
    ObservationId,
    ObservationStatus,
    PredictionStatus,
    Severity,
    ObjectiveStatus,
)
from .model import Experiment, Prediction
from .codec import COLLECTIONS
from .ports import EpistemicGraphPort
from . import links
from .links import CONDITIONED, RESTING_ON
from .reviews import TARGETS, awaiting_review, decided_alone, objections
from .scope import Check, Scope, affected, changed, each, reads

_GROUPED = "~hypothesis_ids"
"""From a hypothesis to the predictions that bear on it."""


def _separated(graph: EpistemicGraphPort, a: str, b: str) -> bool:
    """Whether a pairwise separation says why groups ``a`` and ``b`` are independent."""
    return any(
        {a, b} <= separation.groups
        for sid in links.ids(graph, ("independence_group", a), "~group_a", "pairwise_separation")
        | links.ids(graph, ("independence_group", a), "~group_b", "pairwise_separation")
        | links.ids(graph, ("independence_group", a), "~others", "pairwise_separation")
        if (separation := graph.pairwise_separations[sid])
    )


def _observations_in(graph: EpistemicGraphPort, group: str) -> set[ObservationId]:
    """The observations bearing on the predictions of an independence group."""
    return {
        oid
        for pid in links.ids(graph, ("independence_group", group), "~independence_group", "prediction")
        for oid in graph.predictions[pid].observations
    }


def _retracted(graph: EpistemicGraphPort, hypotheses: set[HypothesisId]) -> set[HypothesisId]:
    """Those of ``hypotheses`` that have been retracted."""
    return {
        hid for hid in hypotheses
        if (hypothesis := graph.hypotheses.get(hid)) is not None
        and hypothesis.status == HypothesisStatus.RETRACTED
    }


_IN_DOUBT = frozenset({AssumptionStatus.FALSIFIED, AssumptionStatus.QUESTIONED})


def _compromised(graph: EpistemicGraphPort, assumptions: set[AssumptionId]) -> list:
    """Those of ``assumptions`` that are falsified or questioned, with each."""
    return [
        (aid, assumption) for aid in sorted(assumptions)
        if (assumption := graph.assumptions.get(aid)) is not None
        and assumption.status in _IN_DOUBT
    ]


def _impact(assumption) -> Severity:
    """How serious it is to rest on a compromised assumption."""
    return Severity.CRITICAL if assumption.status == AssumptionStatus.FALSIFIED else Severity.WARNING


@reads(prediction=())
def validate_tier_constraints(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Validate confidence tier and measurement regime constraints across predictions.

    Enforces the following rules for each prediction in the graph:

    - ``FULLY_SPECIFIED`` predictions must have exactly zero free parameters.
      Violation severity: CRITICAL.
    - ``CONDITIONAL`` predictions should declare at least one assumption in
      ``conditional_on``. Violation severity: WARNING.
    - For ``MEASURED`` regime, an ``observed`` value is required once the
      prediction reaches an adjudicated status (see ``evidence.ADJUDICATED``).
      Violation severity: CRITICAL.
    - For ``BOUND_ONLY`` regime, an ``observed_bound`` is required once
      adjudicated. Violation severity: CRITICAL.

    PENDING and NOT_YET_TESTABLE predictions are allowed to omit observed
    values even when a measurement regime is set, supporting the common
    workflow of registering a prediction before observations are recorded.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All tier/measurement findings found.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.tier == ConfidenceTier.FULLY_SPECIFIED and pred.free_params != 0:
            findings.append(Finding(
                Severity.CRITICAL,
                f"predictions/{pid}",
                f"FULLY_SPECIFIED prediction has {pred.free_params} free params (must be 0)",
            ))
        if pred.tier == ConfidenceTier.CONDITIONAL and not pred.conditional_on and pred.free_params == 0:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                "CONDITIONAL prediction has neither 'conditional_on' assumptions "
                "nor free parameters: expected at least one source of conditionality",
            ))

        requires_recorded_evidence = pred.status in ADJUDICATED

        if (
            requires_recorded_evidence
            and pred.measurement_regime == MeasurementRegime.MEASURED
            and pred.observed is None
        ):
            findings.append(Finding(
                Severity.CRITICAL,
                f"predictions/{pid}",
                "measurement_regime=MEASURED requires an observed value",
            ))
        if (
            requires_recorded_evidence
            and pred.measurement_regime == MeasurementRegime.BOUND_ONLY
            and pred.observed_bound is None
        ):
            findings.append(Finding(
                Severity.CRITICAL,
                f"predictions/{pid}",
                "measurement_regime=BOUND_ONLY requires observed_bound",
            ))
    return findings


@reads(
    independence_group=("member_predictions:independence_group",),
    hypothesis=(
        ":", f"{_GROUPED}:independence_group,status",
        f"{_GROUPED}.independence_group.~group_a:group_a,group_b,others",
        f"{_GROUPED}.independence_group.~group_b:group_a,group_b,others",
        f"{_GROUPED}.independence_group.~others:group_a,group_b,others",
    ),
)
def validate_independence_semantics(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Validate independence group membership and that separations are justified.

    Checks two distinct properties:

    1. **Back-reference consistency** (CRITICAL): Every prediction listed in
       a group's ``member_predictions`` must have its ``independence_group``
       field pointing back to that group.

    2. **Separation completeness** (CRITICAL): Where predictions about the
       same hypothesis belong to different groups, they are about to be
       counted as separate evidence for it, so each pair of these groups must
       be covered by a ``PairwiseSeparation`` that says why. Groups that never bear on
       the same hypothesis need none, and superseded predictions do not count.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All independence-related findings found.
    """
    findings: list[Finding] = []

    for gid, group in each(graph, "independence_group", only):
        for pid in sorted(group.member_predictions):
            pred = graph.predictions.get(pid)
            if pred is None:
                continue
            if pred.independence_group != gid:
                findings.append(Finding(
                    Severity.CRITICAL,
                    f"independence_groups/{gid}",
                    f"Prediction {pid} listed but doesn't back-reference this group",
                ))

    for hid, _ in each(graph, "hypothesis", only):
        groups = {
            pred.independence_group
            for pid in links.ids(graph, ("hypothesis", hid), _GROUPED, "prediction")
            if (pred := graph.predictions[pid]).independence_group is not None
            and pred.status != PredictionStatus.SUPERSEDED
        }
        for a, b in combinations(sorted(groups), 2):
            if not _separated(graph, a, b):
                findings.append(Finding(
                    Severity.CRITICAL,
                    f"hypotheses/{hid}",
                    f"Predictions in {a} and {b} both bear on this hypothesis, and nothing says "
                    f"why they are independent: a pairwise_separation of {a} and {b} is missing "
                    f"(one can cover more groups, as its 'others')",
                ))

    return findings


@reads(pairwise_separation=tuple(
    f"{group}.~independence_group:observations" for group in ("group_a", "group_b", "others")
))
def validate_separated_evidence(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Check that groups said to be independent do not rest on the same data.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: WARNING for each two groups in a ``PairwiseSeparation``
            whose predictions share an observation.
    """
    findings: list[Finding] = []
    for psid, separation in each(graph, "pairwise_separation", only):
        seen = {gid: _observations_in(graph, gid) for gid in separation.groups}
        for a, b in combinations(dict.fromkeys(
            [separation.group_a, separation.group_b, *sorted(separation.others)]
        ), 2):
            if shared := sorted(seen[a] & seen[b]):
                findings.append(Finding(
                    Severity.WARNING,
                    f"pairwise_separations/{psid}",
                    f"{a} and {b} are recorded as independent, "
                    f"but {', '.join(shared)} bears on predictions in both",
                ))
    return findings


@reads(hypothesis=("~hypothesis_ids:analyses",), assumption=(), prediction=())
def validate_coverage(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Check for analysis and prediction coverage gaps across the graph.

    Reports advisory findings for structural blind spots:

    - ``QUANTITATIVE`` hypotheses with no analyses linked to them or to a
      prediction that follows from them (INFO).
    - ``EMPIRICAL`` assumptions with no ``falsifiable_consequence`` (WARNING).
    - Any predictions in ``STRESSED`` status requiring vigilance (INFO).

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All coverage findings found.
    """
    findings: list[Finding] = []

    for cid, hypothesis in each(graph, "hypothesis", only):
        if (
            hypothesis.category == HypothesisCategory.QUANTITATIVE and not hypothesis.analyses
            and not any(
                graph.predictions[pid].analyses
                for pid in links.ids(graph, ("hypothesis", cid), "~hypothesis_ids", "prediction")
            )
        ):
            findings.append(Finding(
                Severity.INFO,
                f"hypotheses/{cid}",
                "Quantitative hypothesis has no linked analyses",
            ))

    for aid, assumption in each(graph, "assumption", only):
        if assumption.type == AssumptionType.EMPIRICAL and not assumption.falsifiable_consequence:
            findings.append(Finding(
                Severity.WARNING,
                f"assumptions/{aid}",
                "Empirical assumption has no falsifiable consequence",
            ))

    for pid, prediction in each(graph, "prediction", only):
        if prediction.status == PredictionStatus.STRESSED:
            findings.append(Finding(
                Severity.INFO,
                f"predictions/{pid}",
                "STRESSED prediction requiring vigilance",
            ))

    return findings


@reads(assumption=(
    ":status,criticality,tested_by,falsifiable_consequence",
    f"{RESTING_ON}:status", f"{CONDITIONED}:status",
))
def validate_untested_assumptions(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag assumptions that need a test and have none.

    One finding per assumption, for the most serious of these reasons:

    - It is LOAD_BEARING, a single point of failure. CRITICAL once an active
      prediction rests on it. Before that it is a WARNING: an assumption has
      to be registered before anything can test it.
    - Its criticality is HIGH. WARNING.
    - It has a ``falsifiable_consequence``, so it could be tested. WARNING.
    - Predictions rest on it, if only by way of their hypotheses. INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: At most one finding per assumption without
            predictions in ``tested_by``. None for assumptions that have been
            falsified, or retired with no active prediction resting on them.
    """
    findings: list[Finding] = []
    untested = {
        aid: assumption for aid, assumption in each(graph, "assumption", only)
        if not assumption.tested_by and assumption.status != AssumptionStatus.FALSIFIED
    }

    def resting(assumptions: Iterable[str], wanted: Callable[[Prediction], bool]) -> set[str]:
        """Return those that a prediction rests on which is one of the wanted ones."""
        starts = [("assumption", aid) for aid in assumptions]
        return {aid for _, aid in links.leading_to(
            graph, starts, (RESTING_ON, CONDITIONED),
            lambda ref: wanted(graph.predictions[ref[1]]),
        )}

    in_use = resting(untested, lambda prediction: prediction.status not in (
        PredictionStatus.REFUTED, PredictionStatus.SUPERSEDED
    ))
    once_used = resting(untested.keys() - in_use, lambda prediction: True)
    for aid, assumption in untested.items():
        actively = aid in in_use
        if assumption.status == AssumptionStatus.RETIRED and not actively:
            continue
        if assumption.criticality == Criticality.LOAD_BEARING:
            severity, message = (
                Severity.CRITICAL,
                "Nothing tests this LOAD_BEARING assumption, and active predictions rest on it: "
                "register a prediction that has it in tests_assumptions",
            ) if actively else (
                Severity.WARNING,
                "Nothing tests this LOAD_BEARING assumption yet: "
                "it needs a test before predictions can rest on it",
            )
        elif assumption.criticality == Criticality.HIGH:
            severity, message = Severity.WARNING, "Nothing tests this assumption of HIGH criticality"
        elif assumption.falsifiable_consequence:
            severity, message = Severity.WARNING, (
                "Nothing tests this assumption, although its falsifiable_consequence says how"
            )
        elif actively or aid in once_used:
            severity, message = Severity.INFO, "Predictions rest on this assumption, and nothing tests it"
        else:
            continue
        findings.append(Finding(severity, f"assumptions/{aid}", message))
    return findings


@reads(prediction=("hypothesis_ids:status",), hypothesis=("depends_on:status",))
def validate_retracted_hypothesis_citations(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag predictions or hypotheses that still cite a retracted hypothesis.

    Retracted hypotheses are invalidated assertions that should not be relied
    upon. Predictions that are open (PENDING, NOT_YET_TESTABLE) or CONFIRMED,
    and active hypotheses (ACTIVE, REVISED, DEFERRED), citing a retracted
    hypothesis are CRITICAL. They need remediation. Predictions that lend it no
    support (REFUTED, STRESSED, INCONCLUSIVE, SUPERSEDED) and terminal
    hypotheses (RETRACTED) are downgraded to INFO: they are part of the record
    of how it fell, and nothing has to be done about them.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One finding per link from a prediction or
            hypothesis to a retracted hypothesis.
    """
    findings: list[Finding] = []
    unsupportive = {
        PredictionStatus.REFUTED, PredictionStatus.STRESSED, PredictionStatus.INCONCLUSIVE,
        PredictionStatus.SUPERSEDED,
    }
    terminal_hyp_statuses = {HypothesisStatus.RETRACTED}

    # One finding per link, so that repairing links one at a time removes
    # findings rather than rewording them.
    for pid, pred in each(graph, "prediction", only):
        for cited in sorted(_retracted(graph, pred.hypothesis_ids)):
            severity = (
                Severity.INFO if pred.status in unsupportive
                else Severity.CRITICAL
            )
            findings.append(Finding(
                severity,
                f"predictions/{pid}",
                f"Prediction cites retracted hypothesis(s): {cited}"
                if severity == Severity.INFO else
                f"Prediction cites retracted hypothesis(s): {cited}. If another hypothesis took "
                f"its place, register the prediction for that one with 'supersedes'",
            ))
    for cid, hypothesis in each(graph, "hypothesis", only):
        for dep in sorted(_retracted(graph, hypothesis.depends_on)):
            severity = (
                Severity.INFO if hypothesis.status in terminal_hyp_statuses
                else Severity.CRITICAL
            )
            findings.append(Finding(
                severity,
                f"hypotheses/{cid}",
                f"Hypothesis depends on retracted hypothesis(s): {dep}",
            ))
    return findings


@reads(prediction=())
def validate_tests_conditional_overlap(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag predictions that both test and condition on the same assumption.

    ``tests_assumptions`` means 'this outcome bears on whether the assumption
    holds'. ``conditional_on`` means 'this prediction is only valid if the
    assumption holds'. These are logically contradictory for the same
    assumption. You cannot simultaneously test something you assume to be
    true. Severity: CRITICAL.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One CRITICAL finding per prediction with overlap
            between ``tests_assumptions`` and ``conditional_on``.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        overlap = pred.tests_assumptions & pred.conditional_on
        if overlap:
            findings.append(Finding(
                Severity.CRITICAL,
                f"predictions/{pid}",
                f"Assumption(s) in both tests_assumptions and conditional_on "
                f"(logically contradictory): {sorted(overlap)}",
            ))
    return findings


@reads(hypothesis=())
def validate_foundational_hypothesis_deps(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag foundational hypotheses that have dependencies on other hypotheses.

    Foundational hypotheses are axioms. By definition they should not depend
    on other hypotheses. Having ``depends_on`` entries on a foundational hypothesis
    indicates a misclassification or structural error. Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per foundational hypothesis with non-empty
            ``depends_on``.
    """
    findings: list[Finding] = []
    for cid, hypothesis in each(graph, "hypothesis", only):
        if hypothesis.type == HypothesisType.FOUNDATIONAL and hypothesis.depends_on:
            findings.append(Finding(
                Severity.WARNING,
                f"hypotheses/{cid}",
                f"Foundational hypothesis has depends_on entries "
                f"(foundational hypotheses are axioms): {sorted(hypothesis.depends_on)}",
            ))
    return findings


@reads(prediction=())
def validate_evidence_consistency(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag logically inconsistent evidence_kind/tier combinations.

    ``FIT_CHECK`` means the model was tuned/calibrated to match this data.
    The only logically consistent ``EvidenceKind`` for a ``FIT_CHECK`` tier
    is ``FIT_CONSISTENCY``.

    - ``FIT_CHECK`` + ``NOVEL_PREDICTION`` is contradictory: a fit check
      cannot be a novel prediction. Severity: WARNING.
    - ``FIT_CHECK`` + ``RETRODICTION`` is contradictory: retrodiction means
      the data was NOT used to fit parameters, but FIT_CHECK means it was.
      Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per prediction with a contradictory
            FIT_CHECK + evidence_kind combination.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.tier == ConfidenceTier.FIT_CHECK:
            if pred.evidence_kind == EvidenceKind.NOVEL_PREDICTION:
                findings.append(Finding(
                    Severity.WARNING,
                    f"predictions/{pid}",
                    "FIT_CHECK prediction marked as NOVEL_PREDICTION: "
                    "fit checks are definitionally not novel predictions",
                ))
            elif pred.evidence_kind == EvidenceKind.RETRODICTION:
                findings.append(Finding(
                    Severity.WARNING,
                    f"predictions/{pid}",
                    "FIT_CHECK prediction marked as RETRODICTION: "
                    "retrodiction means data was not used for fitting, "
                    "which contradicts FIT_CHECK",
                ))
    return findings


@reads(prediction=("conditional_on:status", "conditional_on.~tests_assumptions:status"))
def validate_conditional_assumption_pressure(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag confirmed/stressed predictions conditional on assumptions under pressure.

    If prediction P is conditional on assumption A (A in ``P.conditional_on``),
    and some other prediction Q that explicitly tests A (A in
    ``Q.tests_assumptions``) has been REFUTED, then A is under adversarial
    pressure. P's status was established when A was considered sound; that
    basis is now in question.

    Once someone has questioned the assumption, or given it up, that is what
    ``validate_retracted_references`` and its like report, and nothing is said
    here. Only CONFIRMED and STRESSED predictions are flagged. PENDING predictions
    haven't been confirmed yet (no false sense of security to break), and
    REFUTED predictions are already in a terminal state.

    This does NOT automatically change any prediction's status. It surfaces
    the structural connection so the researcher cannot silently overlook it.
    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per affected prediction and assumption,
            naming the refuted tests.
    """
    findings: list[Finding] = []
    active_statuses = {PredictionStatus.CONFIRMED, PredictionStatus.STRESSED}
    for pid, pred in each(graph, "prediction", only):
        if pred.status not in active_statuses:
            continue
        for aid in sorted(pred.conditional_on):
            assumption = graph.assumptions.get(aid)
            if assumption is None or assumption.status in _IN_DOUBT:
                continue
            refuted = sorted(
                tester for tester in links.ids(graph, ("assumption", aid), "~tests_assumptions", "prediction")
                if graph.predictions[tester].status == PredictionStatus.REFUTED
            )
            if not refuted:
                continue
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"Decided on the condition that {aid} holds, and a test of it was refuted: "
                f"{', '.join(refuted)}. If {aid} no longer holds, say so in its status",
            ))
    return findings


@reads(prediction=())
def validate_stress_criteria(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag STRESSED predictions without explicit stress criteria.

    The boundary between CONFIRMED and STRESSED is philosophically
    ambiguous. Making the researcher declare ``stress_criteria`` upfront
    (what evidence would constitute tension without full refutation)
    ensures the adjudication is explicit and auditable rather than
    ad-hoc. Severity: INFO, since it cannot be made up for afterwards.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One INFO per STRESSED prediction missing
            ``stress_criteria``.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.status == PredictionStatus.STRESSED and not pred.stress_criteria:
            findings.append(Finding(
                Severity.INFO,
                f"predictions/{pid}",
                "STRESSED prediction has no stress_criteria: nothing said beforehand "
                "what would count as tension",
            ))
    return findings


@reads(observation=("related_hypotheses:status", "predictions:status"))
def validate_retracted_observation_citations(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag observations that still link to retracted hypotheses or retracted observations linked to predictions.

    If an observation's ``related_hypotheses`` includes hypotheses that have been
    retracted, that is worth knowing when reading it, and no more than that:
    observations are often what a hypothesis is retracted for (INFO).
    Also flags observations in RETRACTED status that are still linked to
    predictions. Active predictions (PENDING, CONFIRMED, STRESSED,
    NOT_YET_TESTABLE) are WARNING; terminal predictions (REFUTED, SUPERSEDED)
    are downgraded to INFO since they are historical records.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One finding per problematic observation.
    """
    findings: list[Finding] = []
    terminal_pred_statuses = {PredictionStatus.REFUTED, PredictionStatus.SUPERSEDED}
    for oid, obs in each(graph, "observation", only):
        cited = _retracted(graph, obs.related_hypotheses)
        if cited:
            findings.append(Finding(
                Severity.INFO,
                f"observations/{oid}",
                f"Observation references retracted hypothesis(s): {sorted(cited)}",
            ))
        if obs.status == ObservationStatus.RETRACTED and obs.predictions:
            active_preds = {
                pid for pid in obs.predictions
                if (p := graph.predictions.get(pid)) is not None
                and p.status not in terminal_pred_statuses
            }
            terminal_preds = obs.predictions - active_preds
            if active_preds:
                findings.append(Finding(
                    Severity.WARNING,
                    f"observations/{oid}",
                    f"Retracted observation still linked to active prediction(s): "
                    f"{sorted(active_preds)}",
                ))
            if terminal_preds:
                findings.append(Finding(
                    Severity.INFO,
                    f"observations/{oid}",
                    f"Retracted observation linked to terminal prediction(s): "
                    f"{sorted(terminal_preds)}",
                ))
    return findings


@reads(hypothesis=("objectives:status",))
def validate_objective_abandonment_impact(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag hypotheses whose only theoretical motivation comes from terminal objectives.

    If all objectives referenced by a hypothesis have been abandoned, superseded,
    or declared infeasible, the hypothesis has lost its theoretical motivation.
    This does not invalidate the hypothesis (it may still be empirically
    supported), but the researcher should be aware. Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per hypothesis with only terminal
            theoretical motivation.
    """
    findings: list[Finding] = []
    terminal_statuses = {
        ObjectiveStatus.ABANDONED,
        ObjectiveStatus.SUPERSEDED,
        ObjectiveStatus.INFEASIBLE,
    }
    for cid, hypothesis in each(graph, "hypothesis", only):
        if not hypothesis.objectives:
            continue
        all_terminal = all(
            graph.objectives.get(tid) is not None
            and graph.objectives[tid].status in terminal_statuses
            for tid in hypothesis.objectives
        )
        if all_terminal:
            findings.append(Finding(
                Severity.WARNING,
                f"hypotheses/{cid}",
                f"All motivating objectives are terminal: "
                f"{sorted(hypothesis.objectives)}. Hypothesis has lost theoretical "
                f"motivation.",
            ))
    return findings


@reads(prediction=())
def validate_testability_regime_consistency(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag NOT_YET_TESTABLE predictions whose measurement regime contradicts their status.

    A ``NOT_YET_TESTABLE`` prediction that declares ``MEASURED`` or
    ``BOUND_ONLY`` regime is contradictory. The regime claims evidence
    form is known, but the status says no feasible test exists.
    ``UNMEASURED`` is the expected regime for ``NOT_YET_TESTABLE``.
    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per inconsistent prediction.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if (
            pred.status == PredictionStatus.NOT_YET_TESTABLE
            and pred.measurement_regime != MeasurementRegime.UNMEASURED
        ):
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"NOT_YET_TESTABLE prediction has measurement_regime="
                f"{pred.measurement_regime.value}: expected UNMEASURED",
            ))
    return findings


@reads(objective=())
def validate_goal_objective_criteria(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag GOAL objectives without success criteria.

    GOAL objectives represent concrete target outcomes. Without
    ``success_criteria``, there is no way to determine when the
    objective has been achieved. Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per GOAL objective missing
            ``success_criteria``.
    """
    findings: list[Finding] = []
    for oid, obj in each(graph, "objective", only):
        if obj.kind == ObjectiveKind.GOAL and not obj.success_criteria:
            findings.append(Finding(
                Severity.WARNING,
                f"objectives/{oid}",
                "GOAL objective has no success_criteria: "
                "there is no way to determine when this objective is achieved",
            ))
    return findings


@reads(hypothesis=("superseded_by:",), objective=("superseded_by:",), prediction=("supersedes:",))
def validate_supersession_chains(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Validate supersession provenance chains across hypotheses, predictions, and objectives.

    Checks four properties:

    1. **Dangling superseded_by on Hypothesis** (CRITICAL): If set, the
       referenced hypothesis must exist in the graph.
    2. **Missing superseded_by on revised/retracted Hypothesis** (WARNING):
       A REVISED or RETRACTED hypothesis should declare what replaced it to
       maintain a complete provenance chain.
    3. **Dangling superseded_by on Objective** (CRITICAL): If set, the
       referenced objective must exist.
    4. **Missing superseded_by on superseded Objective** (WARNING): A
       SUPERSEDED objective should declare its successor.
    5. **Dangling supersedes on Prediction** (CRITICAL): If set, the
       referenced predecessor prediction must exist.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All supersession-chain findings found.
    """
    findings: list[Finding] = []

    # Hypotheses
    for hid, hyp in each(graph, "hypothesis", only):
        if hyp.superseded_by is not None and hyp.superseded_by not in graph.hypotheses:
            findings.append(Finding(
                Severity.CRITICAL,
                f"hypotheses/{hid}",
                f"superseded_by references non-existent hypothesis: {hyp.superseded_by}",
            ))
        if hyp.status == HypothesisStatus.REVISED and hyp.superseded_by is None:
            findings.append(Finding(
                Severity.WARNING,
                f"hypotheses/{hid}",
                "REVISED hypothesis has no superseded_by: "
                "provenance chain is incomplete",
            ))

    # Objectives
    for oid, obj in each(graph, "objective", only):
        if obj.superseded_by is not None and obj.superseded_by not in graph.objectives:
            findings.append(Finding(
                Severity.CRITICAL,
                f"objectives/{oid}",
                f"superseded_by references non-existent objective: {obj.superseded_by}",
            ))
        if obj.status == ObjectiveStatus.SUPERSEDED and obj.superseded_by is None:
            findings.append(Finding(
                Severity.WARNING,
                f"objectives/{oid}",
                "SUPERSEDED objective has no superseded_by: "
                "provenance chain is incomplete",
            ))

    # Predictions
    for pid, pred in each(graph, "prediction", only):
        if pred.supersedes is not None and pred.supersedes not in graph.predictions:
            findings.append(Finding(
                Severity.CRITICAL,
                f"predictions/{pid}",
                f"supersedes references non-existent prediction: {pred.supersedes}",
            ))

    return findings


@reads(prediction=("observations:status",))
def validate_compromised_observation_basis(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag active predictions whose supporting observations are disputed or retracted.

    If a CONFIRMED or STRESSED prediction has observations that have been
    DISPUTED or RETRACTED, the empirical basis for the adjudication is
    compromised. The researcher should review whether the prediction's
    status is still warranted.

    Only active adjudicated predictions (CONFIRMED, STRESSED) are flagged.
    PENDING predictions haven't been adjudicated yet, and terminal predictions
    (REFUTED, SUPERSEDED) are historical records. Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per affected prediction, identifying
            the compromised observations.
    """
    findings: list[Finding] = []
    active_adjudicated = {PredictionStatus.CONFIRMED, PredictionStatus.STRESSED}
    compromised_statuses = {ObservationStatus.DISPUTED, ObservationStatus.RETRACTED}

    for pid, pred in each(graph, "prediction", only):
        if pred.status not in active_adjudicated:
            continue
        bad_obs = {
            oid for oid in pred.observations
            if (obs := graph.observations.get(oid)) is not None
            and obs.status in compromised_statuses
        }
        if bad_obs:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"{pred.status.value} prediction has disputed/retracted "
                f"observation(s): {sorted(bad_obs)}: adjudication basis "
                f"may be compromised",
            ))
    return findings


@reads(prediction=("~supersedes:",))
def validate_supersession_status_consistency(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag predictions with inconsistent supersession link/status pairing.

    Two checks:

    1. If prediction B has ``supersedes = A``, then A's status should be
       ``SUPERSEDED``. If A is still active, the supersession is incomplete.
       A REFUTED prediction stays refuted. Severity: WARNING.
    2. If a prediction has status ``SUPERSEDED`` but no other prediction in
       the graph has ``supersedes`` pointing to it, the successor is missing.
       Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All supersession-status findings found.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        successors = sorted(links.ids(graph, ("prediction", pid), "~supersedes", "prediction"))
        # Check 1: a prediction something supersedes should be SUPERSEDED
        if pred.status not in {PredictionStatus.SUPERSEDED, PredictionStatus.REFUTED}:
            for successor in successors:
                findings.append(Finding(
                    Severity.WARNING,
                    f"predictions/{pid}",
                    f"Prediction is superseded by {successor} but status is "
                    f"{pred.status.value}, not SUPERSEDED",
                ))
        # Check 2: SUPERSEDED predictions should have a successor
        if pred.status == PredictionStatus.SUPERSEDED and not successors:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                "SUPERSEDED prediction has no successor: "
                "no other prediction declares supersedes pointing to it",
            ))
    return findings


@reads(prediction=())
def validate_refutation_criteria(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag REFUTED predictions without explicit refutation criteria.

    If a prediction has been adjudicated as REFUTED but never declared
    ``refutation_criteria``, the refutation is ad-hoc and unauditable.
    The criteria should make it clear what evidence threshold was crossed.
    A claim that says by itself when it fails, such as a range, needs none
    (see ``criteria.checkable``). Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per REFUTED prediction missing
            ``refutation_criteria``.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if (
            pred.status == PredictionStatus.REFUTED and not pred.refutation_criteria
            and not checkable(pred)
        ):
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                "REFUTED prediction has no refutation_criteria: the basis "
                "for refutation should be declared explicitly for auditability",
            ))
    return findings


@reads(prediction=())
def validate_observed_but_pending(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag predictions with recorded evidence that have not been adjudicated.

    If a prediction has ``observed`` or ``observed_bound`` set but status
    is still ``PENDING``, evidence has been recorded but the researcher
    has not yet adjudicated. This is a workflow completeness nudge, not
    an error. Severity: INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One INFO per prediction with evidence but PENDING
            status.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.status != PredictionStatus.PENDING:
            continue
        has_evidence = pred.observed is not None or pred.observed_bound is not None
        if has_evidence:
            findings.append(Finding(
                Severity.INFO,
                f"predictions/{pid}",
                "Prediction has recorded observed data but status is still "
                "PENDING: evidence may be ready for adjudication",
            ))
    return findings


@reads(hypothesis=("~hypothesis_ids:status",))
def validate_deferred_hypothesis_active_predictions(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag DEFERRED hypotheses that still have active predictions.

    If a hypothesis has status ``DEFERRED`` (investigation paused) but
    predictions derived from it are still ``PENDING``, ``CONFIRMED``, or
    ``STRESSED``, those predictions are in limbo. Their theoretical basis
    is on hold but they are being treated as active. Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per DEFERRED hypothesis with active
            predictions.
    """
    findings: list[Finding] = []
    active_pred_statuses = {
        PredictionStatus.PENDING,
        PredictionStatus.CONFIRMED,
        PredictionStatus.STRESSED,
    }
    for cid, hypothesis in each(graph, "hypothesis", only):
        if hypothesis.status != HypothesisStatus.DEFERRED:
            continue
        active_preds = [
            pid for pid in links.ids(graph, ("hypothesis", cid), "~hypothesis_ids", "prediction")
            if graph.predictions[pid].status in active_pred_statuses
        ]
        if active_preds:
            findings.append(Finding(
                Severity.WARNING,
                f"hypotheses/{cid}",
                f"DEFERRED hypothesis still has active prediction(s): "
                f"{sorted(active_preds)}: their theoretical basis is on hold",
            ))
    return findings


@reads(prediction=())
def validate_orphaned_predictions(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag predictions with no hypothesis derivation chain.

    A prediction with empty ``hypothesis_ids`` has no logical root. It
    is an assertion without a derivation chain. This is common during
    early exploratory work but should be resolved as the graph matures.
    Severity: INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One INFO per prediction with empty ``hypothesis_ids``.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if not pred.hypothesis_ids:
            findings.append(Finding(
                Severity.INFO,
                f"predictions/{pid}",
                "Prediction has no hypothesis_ids: no derivation chain "
                "connects it to the reasoning graph",
            ))
    return findings


def validate_prediction_transition(
    graph: EpistemicGraphPort,
    pid: str,
    new_status: PredictionStatus,
) -> list[Finding]:
    """Validate semantic concerns for a proposed prediction status transition.

    Returns warnings for transitions that are technically valid but may
    indicate incomplete researcher intent. Hard blocks (logically
    impossible transitions) are enforced by graph mutation guards in
    ``graph.py``. This function only surfaces advisory findings.

    Not part of ``validate_all``, and not called by the gateway. It is for
    previewing a transition before committing it.

    Checks:
        - Transitioning to STRESSED without ``stress_criteria`` defined.
        - Transitioning to REFUTED without ``refutation_criteria`` defined.
        - Transitioning to NOT_YET_TESTABLE with a non-UNMEASURED
          ``measurement_regime``.

    Args:
        graph: The epistemic graph containing the prediction.
        pid: The prediction ID being transitioned.
        new_status: The proposed new status.

    Returns:
        list[Finding]: Transition-specific warnings (never CRITICAL).
    """
    findings: list[Finding] = []
    pred = graph.predictions.get(pid)
    if pred is None:
        return findings

    if new_status == PredictionStatus.STRESSED and not pred.stress_criteria:
        findings.append(Finding(
            Severity.WARNING,
            f"predictions/{pid}",
            "Transitioning to STRESSED without stress_criteria: "
            "consider documenting what evidence threshold separates "
            "STRESSED from REFUTED",
        ))
    if (
        new_status == PredictionStatus.REFUTED and not pred.refutation_criteria
        and not checkable(pred)
    ):
        findings.append(Finding(
            Severity.WARNING,
            f"predictions/{pid}",
            "Transitioning to REFUTED without refutation_criteria: "
            "consider documenting what evidence constituted decisive "
            "refutation",
        ))
    if (
        new_status == PredictionStatus.NOT_YET_TESTABLE
        and pred.measurement_regime != MeasurementRegime.UNMEASURED
    ):
        findings.append(Finding(
            Severity.WARNING,
            f"predictions/{pid}",
            f"Transitioning to NOT_YET_TESTABLE but measurement_regime "
            f"is {pred.measurement_regime.value}: consider whether "
            f"UNMEASURED is more appropriate",
        ))
    return findings


@reads(hypothesis=("assumptions:status",), prediction=("conditional_on:status",))
def validate_falsified_assumption_impact(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag active entities that depend on FALSIFIED or QUESTIONED assumptions.

    When an assumption's status is FALSIFIED, all entities that depend on it
    need re-evaluation:

    - Active hypotheses whose ``assumptions`` set includes the assumption.
      FALSIFIED → CRITICAL; QUESTIONED → WARNING.
    - Active predictions whose ``conditional_on`` includes the assumption.
      FALSIFIED → CRITICAL; QUESTIONED → WARNING.

    Terminal entities (hypotheses that were retracted or replaced,
    REFUTED/SUPERSEDED predictions) are excluded. They are historical records.

    This complements ``validate_conditional_assumption_pressure`` (which checks
    if *testing predictions* have been REFUTED) by directly inspecting the
    assumption's own lifecycle status.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One finding per affected entity.
    """
    findings: list[Finding] = []
    active_pred_statuses = {
        PredictionStatus.PENDING,
        PredictionStatus.CONFIRMED,
        PredictionStatus.STRESSED,
        PredictionStatus.NOT_YET_TESTABLE,
    }

    for cid, hyp in each(graph, "hypothesis", only):
        if not in_play(hyp):
            continue
        for aid, assumption in _compromised(graph, hyp.assumptions):
            findings.append(Finding(
                _impact(assumption),
                f"hypotheses/{cid}",
                f"Hypothesis references {assumption.status.value} assumption "
                f"{aid}: re-evaluation needed",
            ))

    for pid, pred in each(graph, "prediction", only):
        if pred.status not in active_pred_statuses:
            continue
        for aid, assumption in _compromised(graph, pred.conditional_on):
            findings.append(Finding(
                _impact(assumption),
                f"predictions/{pid}",
                f"Prediction is conditional on {assumption.status.value} "
                f"assumption {aid}: validity basis compromised",
            ))

    return findings


@reads(prediction=())
def validate_adjudication_has_observations(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag adjudicated predictions with no linked observations.

    When a prediction is CONFIRMED, STRESSED, or REFUTED, its adjudication
    should be grounded in empirical evidence linked via the ``observations``
    set. A prediction adjudicated without any observation links has an
    unauditable empirical basis.

    UNMEASURED regime predictions are exempt. They have no direct
    measurement path by definition.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per adjudicated prediction with empty
            ``observations``.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if (
            pred.status in ADJUDICATED
            and pred.measurement_regime != MeasurementRegime.UNMEASURED
            and not pred.observations
        ):
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"{pred.status.value} prediction has no linked observations: "
                f"adjudication should be grounded in empirical evidence",
            ))
    return findings


@reads(prediction=("evidence_refs",))
def validate_adjudication_rationale(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag adjudicated predictions without an adjudication rationale.

    When a prediction is CONFIRMED, STRESSED, or REFUTED, the researcher
    should document *why*. What evidence was decisive and how it maps to
    the adjudication thresholds. Without ``adjudication_rationale``, the
    decision is unauditable. The same goes for a rationale whose cited
    evidence has since been edited or removed: it no longer shows what the
    decision was based on.

    Completes the adjudication documentation triad alongside
    ``validate_stress_criteria`` and ``validate_refutation_criteria``.

    Severity: WARNING. A rationale that cites no evidence is INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: Findings for adjudicated predictions whose rationale
            is missing, cites nothing, or cites evidence that has changed.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.status not in ADJUDICATED:
            continue
        rationale = pred.adjudication_rationale
        if rationale is None or not rationale.text.strip():
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"{pred.status.value} prediction has no adjudication_rationale: "
                f"document the evidence and reasoning behind the adjudication",
            ))
            continue
        if not rationale.evidence_refs:
            findings.append(Finding(
                Severity.INFO,
                f"predictions/{pid}",
                "adjudication_rationale cites no evidence_refs: name the "
                "observations or analyses the decision rests on",
            ))
        for problem in evidence_drift(graph, rationale):
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"Cited evidence {problem}: the adjudication needs another look",
            ))
    return findings


@reads(prediction=("observations", "~prediction"))
def validate_independence_of_adjudication(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag verdicts that nobody but whoever decided them has looked at.

    Self-attestation is weaker than an independent reading of the same
    evidence. This surfaces the pattern without blocking it, until someone
    else reviews the verdict (see ``reviews.awaiting_review``).

    Severity: WARNING if whoever decided it also recorded all of the evidence
    it cites, INFO if others did.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One per such verdict. The message is the same for all
            verdicts by one party, so that they can be listed together.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        author = awaiting_review(graph, pred)
        if author is None:
            continue
        alone = decided_alone(graph, pred)
        findings.append(Finding(
            Severity.WARNING if alone else Severity.INFO,
            f"predictions/{pid}",
            f"Decided by {author!r}, who also recorded all of the evidence: "
            f"awaits review by someone else" if alone else
            f"Decided by {author!r}: awaits review by someone else",
        ))
    return findings


@reads(
    prediction=("~prediction",), hypothesis=("~hypothesis",), assumption=("~assumption",),
)
def validate_open_objections(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag verdicts, hypotheses and assumptions that someone objects to.

    The finding stays until whoever objected withdraws it, or what they object
    to gives way (see ``reviews.is_open``). An answer does not close it.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per objection, with the reason for it.
    """
    return [
        Finding(
            Severity.WARNING,
            f"{COLLECTIONS[resource]}/{identifier}",
            f"{review.by or 'Someone'} objects"
            + (f" ({review.id})" if review.id else "") + f": {review.note}"
            + (f". {review.replied_by or 'Someone'} replied: {review.reply}" if review.reply else ""),
        )
        for resource in TARGETS
        for identifier, _ in each(graph, resource, only)
        for review in objections(graph, resource, identifier)
    ]


@reads(analysis=(
    "uses_parameters:value,unit,uncertainty,last_modified",
    "~analyses:", "hypotheses_covered.~depends_on*.~hypothesis_ids:",
))
def validate_stale_analyses(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag analyses whose recorded result predates a change in their parameters.

    Severity: WARNING, naming the predictions downstream.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per stale analysis.
    """
    findings: list[Finding] = []
    for anid, analysis in each(graph, "analysis", only):
        stale = stale_parameters(graph, analysis)
        if not stale:
            continue
        affected = links.ids(graph, ("analysis", anid), "~analyses", "prediction")
        affected |= links.ids(
            graph, ("analysis", anid), "hypotheses_covered.~depends_on*.~hypothesis_ids", "prediction"
        )
        message = (
            f"Analysis result is stale: parameter(s) {sorted(stale)} "
            f"changed after it was recorded"
        )
        if affected:
            message += f". Affected predictions: {sorted(affected)}"
        findings.append(Finding(Severity.WARNING, f"analyses/{anid}", message))
    return findings


@reads(hypothesis=("~hypothesis_ids:",))
def validate_hypothesis_refutation_criteria(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag active hypotheses with predictions but no refutation criteria.

    Popper's falsifiability principle requires that a hypothesis declare
    what would refute it. During early-stage exploration, ``refutation_criteria``
    is optional. But once a hypothesis has predictions testing its
    consequences, it is mature enough that the researcher should have
    articulated what evidence would constitute refutation.

    Only ACTIVE hypotheses with at least one prediction in their derivation
    chain are flagged. Severity: INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One INFO per mature hypothesis missing
            ``refutation_criteria``.
    """
    findings: list[Finding] = []
    for cid, hyp in each(graph, "hypothesis", only):
        if (
            hyp.status == HypothesisStatus.ACTIVE
            and not hyp.refutation_criteria
            and links.ids(graph, ("hypothesis", cid), "~hypothesis_ids", "prediction")
        ):
            findings.append(Finding(
                Severity.INFO,
                f"hypotheses/{cid}",
                "Active hypothesis with predictions but no refutation_criteria: "
                "consider documenting what evidence would refute this hypothesis",
            ))
    return findings


@reads(discovery=())
def validate_discovery_integration_consistency(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag INTEGRATED discoveries with no structural links to the graph.

    A discovery with status ``INTEGRATED`` claims it has been incorporated
    into hypotheses or predictions. If both ``related_hypotheses`` and
    ``related_predictions`` are empty, the claim is unsubstantiated. The
    researcher should either add links or revert the status to ``NEW``.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per INTEGRATED discovery with no links.
    """
    findings: list[Finding] = []
    for did, disc in each(graph, "discovery", only):
        if (
            disc.status == DiscoveryStatus.INTEGRATED
            and not disc.related_hypotheses
            and not disc.related_predictions
        ):
            findings.append(Finding(
                Severity.WARNING,
                f"discoveries/{did}",
                "INTEGRATED discovery has no related_hypotheses or "
                "related_predictions: integration claim is unsubstantiated",
            ))
    return findings


@reads(prediction=("supersedes*:",), hypothesis=("superseded_by*:",), objective=("superseded_by*:",))
def validate_supersession_cycles(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Detect cycles in supersession chains across predictions, hypotheses, and objectives.

    Supersession is inherently a DAG: "A was replaced by B which was
    replaced by C" forms a linear provenance chain. A cycle
    (A → B → A) is incoherent and indicates a data entry error.

    Checks three independent chains:

    1. Prediction ``supersedes`` chains.
    2. Hypothesis ``superseded_by`` chains.
    3. Objective ``superseded_by`` chains.

    Severity: CRITICAL.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One CRITICAL finding per entity involved in a
            supersession cycle.
    """
    findings: list[Finding] = []

    # Prediction supersedes chains (forward: new → old)
    for pid, _ in each(graph, "prediction", only):
        visited: set[str] = set()
        current = pid
        while current is not None:
            if current in visited:
                findings.append(Finding(
                    Severity.CRITICAL,
                    f"predictions/{pid}",
                    f"Prediction supersession chain starting at {pid} "
                    f"contains a cycle (reached {current} twice)",
                ))
                break
            visited.add(current)
            pred = graph.predictions.get(current)
            current = pred.supersedes if pred is not None else None

    # Hypothesis superseded_by chains (forward: old → new)
    for hid, _ in each(graph, "hypothesis", only):
        visited = set()
        current = hid
        while current is not None:
            if current in visited:
                findings.append(Finding(
                    Severity.CRITICAL,
                    f"hypotheses/{hid}",
                    f"Hypothesis supersession chain starting at {hid} "
                    f"contains a cycle (reached {current} twice)",
                ))
                break
            visited.add(current)
            hyp = graph.hypotheses.get(current)
            current = hyp.superseded_by if hyp is not None else None

    # Objective superseded_by chains (forward: old → new)
    for oid, _ in each(graph, "objective", only):
        visited = set()
        current = oid
        while current is not None:
            if current in visited:
                findings.append(Finding(
                    Severity.CRITICAL,
                    f"objectives/{oid}",
                    f"Objective supersession chain starting at {oid} "
                    f"contains a cycle (reached {current} twice)",
                ))
                break
            visited.add(current)
            obj = graph.objectives.get(current)
            current = obj.superseded_by if obj is not None else None

    return findings


@reads(hypothesis=("~hypothesis_ids:",))
def validate_hypothesis_empirical_interface(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag active hypotheses with no predictions in the graph.

    Popper's falsifiability principle: a scientific hypothesis must
    generate testable predictions. An ACTIVE hypothesis with zero
    predictions citing it anywhere in the graph has no empirical
    interface. It cannot be confirmed, stressed, or refuted.

    This is expected during early-stage development. But as the graph
    matures, hypotheses without predictions represent blind spots in
    the testing strategy.

    Only ACTIVE hypotheses are flagged. DEFERRED, REVISED, and
    RETRACTED hypotheses have other lifecycle semantics.

    Severity: INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One INFO per active hypothesis with no predictions.
    """
    findings: list[Finding] = []
    for cid, hyp in each(graph, "hypothesis", only):
        if (
            hyp.status == HypothesisStatus.ACTIVE
            and not links.ids(graph, ("hypothesis", cid), "~hypothesis_ids", "prediction")
        ):
            findings.append(Finding(
                Severity.INFO,
                f"hypotheses/{cid}",
                "Active hypothesis has no predictions: no empirical "
                "interface exists to test or refute it",
            ))
    return findings


@reads(dead_end=())
def validate_disconnected_dead_ends(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag dead ends with no structural links to the reasoning graph.

    A dead end records what was tried and why it failed. Without links
    to ``related_hypotheses`` or ``related_predictions``, the dead end
    is a free-floating note disconnected from the research context.
    Linking it to the hypotheses or predictions that failed improves
    navigability and prevents future researchers from repeating the
    same approaches.

    Severity: INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One INFO per dead end with no structural links.
    """
    findings: list[Finding] = []
    for did, de in each(graph, "dead_end", only):
        if not de.related_hypotheses and not de.related_predictions:
            findings.append(Finding(
                Severity.INFO,
                f"dead_ends/{did}",
                "Dead end has no related_hypotheses or related_predictions: "
                "consider linking it to the reasoning it emerged from",
            ))
    return findings


@reads(experiment=("predictions_tested:status",))
def validate_experiment_coverage(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Validate structural completeness of experiment records.

    Enforces the following rules:

    - A ``COMPLETE`` experiment with no recorded observations is suspicious:
      it concluded but nothing was captured. Severity: WARNING.
    - A ``PLANNED`` or ``RUNNING`` experiment whose every ``predictions_tested``
      is already in a terminal adjudicated state (CONFIRMED, REFUTED, or
      SUPERSEDED) may represent a stale plan. Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All experiment coverage findings.
    """
    findings: list[Finding] = []
    terminal_statuses = {
        PredictionStatus.CONFIRMED,
        PredictionStatus.REFUTED,
        PredictionStatus.SUPERSEDED,
    }
    active_statuses = {
        ExperimentStatus.PLANNED,
        ExperimentStatus.RUNNING,
    }
    for eid, exp in each(graph, "experiment", only):
        if exp.status == ExperimentStatus.COMPLETE and not exp.observations:
            findings.append(Finding(
                Severity.WARNING,
                f"experiments/{eid}",
                "COMPLETE experiment has no recorded observations",
            ))
        if exp.status in active_statuses and exp.predictions_tested:
            all_terminal = all(
                graph.predictions[pid].status in terminal_statuses
                for pid in exp.predictions_tested
                if pid in graph.predictions
            )
            if all_terminal:
                findings.append(Finding(
                    Severity.WARNING,
                    f"experiments/{eid}",
                    f"{exp.status.value.upper()} experiment targets only terminal predictions"
                    " — plan may be stale",
                ))
    return findings


@reads(experiment=(
    "replicate_of:status,predictions_tested", "predictions_tested:hypothesis_ids",
    "replicate_of.predictions_tested:hypothesis_ids",
))
def validate_replicate_coherence(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag replication relationships that are structurally incoherent.

    - A replicate that points to an ``ABANDONED`` parent experiment is
      suspicious: if the original was abandoned, replicating it is
      unlikely to be intentional. Severity: WARNING.
    - A replicate that tests neither the predictions of its parent nor others
      about the same hypotheses is likely a misconfigured link. An independent
      replication has predictions of its own, in a group of their own.
      Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All replication coherence findings.
    """
    findings: list[Finding] = []
    for eid, exp in each(graph, "experiment", only):
        if exp.replicate_of is None:
            continue
        parent = graph.experiments.get(exp.replicate_of)
        if parent is None:
            # BrokenReferenceError would have been raised at registration;
            # this is a defensive no-op for removed experiments.
            continue
        if parent.status == ExperimentStatus.ABANDONED:
            findings.append(Finding(
                Severity.WARNING,
                f"experiments/{eid}",
                f"Replicates ABANDONED experiment {exp.replicate_of}",
            ))
        if (
            exp.predictions_tested
            and parent.predictions_tested
            and not (exp.predictions_tested & parent.predictions_tested)
            and not (_behind(graph, exp) & _behind(graph, parent))
        ):
            findings.append(Finding(
                Severity.WARNING,
                f"experiments/{eid}",
                f"Said to replicate {exp.replicate_of}, but tests other predictions, "
                f"about other hypotheses",
            ))
    return findings


def _behind(graph: EpistemicGraphPort, experiment: Experiment) -> set[HypothesisId]:
    """The hypotheses that an experiment's predictions follow from."""
    return {
        hid for pid in experiment.predictions_tested if pid in graph.predictions
        for hid in graph.predictions[pid].hypothesis_ids
    }


VALIDATORS = (
    validate_retracted_hypothesis_citations,
    validate_tests_conditional_overlap,
    validate_tier_constraints,
    validate_evidence_consistency,
    validate_independence_semantics,
    validate_separated_evidence,
    validate_coverage,
    validate_untested_assumptions,
    validate_foundational_hypothesis_deps,
    validate_conditional_assumption_pressure,
    validate_stress_criteria,
    validate_retracted_observation_citations,
    validate_objective_abandonment_impact,
    validate_supersession_chains,
    validate_testability_regime_consistency,
    validate_goal_objective_criteria,
    validate_compromised_observation_basis,
    validate_supersession_status_consistency,
    validate_refutation_criteria,
    validate_observed_but_pending,
    validate_deferred_hypothesis_active_predictions,
    validate_orphaned_predictions,
    validate_falsified_assumption_impact,
    validate_adjudication_has_observations,
    validate_adjudication_rationale,
    validate_hypothesis_refutation_criteria,
    validate_discovery_integration_consistency,
    validate_supersession_cycles,
    validate_hypothesis_empirical_interface,
    validate_disconnected_dead_ends,
    validate_experiment_coverage,
    validate_replicate_coherence,
    validate_independence_of_adjudication,
    validate_open_objections,
    validate_stale_analyses,
    *_invariants_adjudication.VALIDATORS,
)
"""Every rule ``validate_all`` applies, in the order findings are reported."""


def validate_all(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Run all domain invariant validators and return the combined findings.

    Structural invariants (refs exist, no cycles, bidirectional links) are
    enforced at mutation time in ``graph.py``; this function covers the
    on-demand semantic checks.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: All findings, in the order of ``VALIDATORS``.
    """
    return [finding for validate in VALIDATORS for finding in validate(graph, only)]


_WHOLE = 16
"""A change to more than one record in this many is checked as a whole."""


def _size(graph: EpistemicGraphPort) -> int:
    return sum(len(getattr(graph, attr)) for attr in COLLECTIONS.values())


def check_change(
    before: EpistemicGraphPort, after: EpistemicGraphPort
) -> tuple[list[Finding], list[Finding]]:
    """Return the findings a change may alter, as they were and as they are.

    What ``compare`` does, for every rule there is.

    Args:
        before: The graph before the change.
        after: The graph after it.

    Returns:
        tuple[list[Finding], list[Finding]]: The findings on the records a
            change may affect, before it and after it.
    """
    return compare(VALIDATORS, before, after)


def compare(
    checks: Iterable[Check], before: EpistemicGraphPort, after: EpistemicGraphPort
) -> tuple[list, list]:
    """Return what checks find that a change may alter, as it was and as it is.

    Only the records from which a check can reach what changed are checked,
    so this costs what the change touches, not the size of the graph.
    Findings on all other records are the same before and after. A change to
    much of the graph, such as restoring a snapshot, is checked whole, which
    is then cheaper.

    This relies on links agreeing at both ends where the graph keeps them so
    (``links.BACKLINKS``), as every change made through the graph does. A
    stored graph edited by hand may not; ``check_refs`` reports that.

    Args:
        checks: The checks, each marked with ``scope.reads``.
        before: The graph before the change.
        after: The graph after it.

    Returns:
        tuple[list, list]: What they find on the records a change may affect,
            before it and after it.
    """
    records = changed(before, after)
    if not records:
        return [], []
    was: list = []
    now: list = []
    whole = len(records) * _WHOLE > _size(before) + _size(after)
    walked: dict = {}
    for check in checks:
        scope = None if whole else affected(check, before, after, records, walked)
        if whole or scope:
            was.extend(check(before, scope))
            now.extend(check(after, scope))
    return was, now
