"""Validation rules on whether predictions were judged fairly.

Does the verdict match the numbers? Were the terms fixed before the evidence
arrived? Is all of the evidence still there, and accounted for? And once a
prediction is refuted, does anything it rested on give way?

Each function is pure: (EpistemicGraph) -> list[Finding]. None of them says
that a decision is wrong, only what does not add up without an explanation.
"""
from __future__ import annotations

from . import links
from .criteria import FAR, NEAR, observed_conflict, outcome
from .evidence import (
    ADJUDICATED, changed_terms, cited_ids, standing_observations, tests_decided,
)
from .model import Observation, Prediction
from .ports import EpistemicGraphPort
from .scope import Scope, each, reads
from .types import (
    AssumptionStatus,
    EvidenceKind,
    Finding,
    HypothesisStatus,
    PredictionStatus,
    Severity,
)

_FIRM = frozenset({PredictionStatus.CONFIRMED, PredictionStatus.REFUTED})

_PREMISES = "hypothesis_ids.depends_on*.assumptions.depends_on*"
"""From a prediction to the assumptions under its hypotheses."""


@reads(prediction=())
def validate_verdict_against_numbers(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag verdicts that what was observed speaks against, or does not settle.

    A range is compared with the observed value, and so are true and false.
    Numbers are compared only when at least one of them has an uncertainty.
    There may be good reasons to decide otherwise, such as an asymmetric
    error, which is why this does not block.

    Severity: WARNING. INFO if there was nothing to compare, because what was
    predicted is a sentence.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One per verdict that its outcome does not bear out (see
            ``criteria.outcome``): confirmed, stressed or inconclusive when
            the prediction failed, refuted when it did not, and either
            confirmed or refuted when it is too close to call.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.status not in ADJUDICATED:
            continue
        result, severity = outcome(pred), Severity.WARNING
        if result is None:
            if not isinstance(pred.predicted, str) or pred.status == PredictionStatus.INCONCLUSIVE:
                continue
            if not any(letter.isdigit() for letter in pred.predicted):
                severity = Severity.INFO
            said = "nothing could check this verdict, because what was predicted is text"
        elif result.met is None and pred.status in _FIRM:
            said = f"{result.text}. That is what 'inconclusive' is for"
        elif result.met is False and pred.status != PredictionStatus.REFUTED:
            said = result.text
        elif result.met and pred.status == PredictionStatus.REFUTED:
            said = result.text
        else:
            continue
        findings.append(
            Finding(severity, f"predictions/{pid}", f"{pred.status.value} prediction, but {said}")
        )
    return findings


@reads(prediction=("observations",))
def validate_observed_against_observations(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag an ``observed`` value, or its uncertainty, that is not what the evidence says.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per prediction with such a value (see
            ``criteria.observed_conflict``).
    """
    return [
        Finding(Severity.WARNING, f"predictions/{pid}", conflict)
        for pid, pred in each(graph, "prediction", only)
        if (conflict := observed_conflict(graph, pred)) is not None
    ]


@reads(prediction=(
    "tests_assumptions:status", "hypothesis_ids.depends_on*:status", f"{_PREMISES}:status",
    "conditional_on.depends_on*:status",
))
def validate_refutation_consequences(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag refuted predictions after which everything they rest on still stands.

    A prediction follows from its premises taken together. If it is refuted,
    at least one of them does not hold. Which one is for the researcher to
    decide, but someone has to: until then the graph asserts premises whose
    consequence is known to be false.

    A premise has given way when a hypothesis is no longer ACTIVE, or an
    assumption is QUESTIONED or FALSIFIED. Predictions that test an
    assumption are left to ``validate_refuted_assumption_tests``.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per such prediction, naming the premises.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.status != PredictionStatus.REFUTED or not pred.hypothesis_ids:
            continue
        if any(_holds(graph, aid) for aid in pred.tests_assumptions):
            continue
        hypotheses = set(pred.hypothesis_ids)
        for hid in pred.hypothesis_ids:
            hypotheses |= graph.hypothesis_lineage(hid)
        assumptions = (
            graph.prediction_implicit_assumptions(pid) | pred.conditional_on
            | pred.tests_assumptions
        )
        if all(
            graph.hypotheses[hid].status == HypothesisStatus.ACTIVE
            for hid in hypotheses if hid in graph.hypotheses
        ) and all(_holds(graph, aid) for aid in assumptions):
            premises = ", ".join([*sorted(hypotheses), *sorted(assumptions)])
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"refuted prediction, but everything it follows from is still upheld "
                f"({premises}): retract or revise a hypothesis, or question an assumption",
            ))
    return findings


@reads(assumption=("tested_by:status",))
def validate_refuted_assumption_tests(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag assumptions that are still upheld although a test of them failed.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per ACTIVE assumption with a REFUTED
            prediction that tests it.
    """
    findings: list[Finding] = []
    for aid, assumption in each(graph, "assumption", only):
        if assumption.status != AssumptionStatus.ACTIVE:
            continue
        failed = sorted(
            pid for pid in assumption.tested_by
            if pid in graph.predictions
            and graph.predictions[pid].status == PredictionStatus.REFUTED
        )
        if failed:
            findings.append(Finding(
                Severity.WARNING,
                f"assumptions/{aid}",
                f"Assumption is still active, but {', '.join(failed)}, which tests it, "
                f"was refuted: mark it as questioned or falsified",
            ))
    return findings


@reads(prediction=())
def validate_terms_after_evidence(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag predictions reworded after there was evidence to judge them by.

    Covers what is claimed (such as ``predicted``), by what standard it is
    judged (such as ``refutation_criteria``), and what it follows from.
    Changing any of these with the outcome in sight makes a prediction easier
    to confirm. A new prediction that ``supersedes`` the old one does not.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per prediction, with the old and new values.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        changes = changed_terms(pred)
        if changes:
            details = "; ".join(
                f"{name} was {_brief(then)}, now {_brief(now)}"
                for name, (then, now) in changes.items()
            )
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"Changed after its evidence was in: {details}",
            ))
    return findings


@reads(hypothesis=("~hypothesis_ids:id,sequence,grounds",))
def validate_hypothesis_after_verdicts(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag hypotheses that say something else than when a prediction of theirs was decided.

    A verdict says something about the hypothesis as it was. Rewording it with
    the outcome in sight, or no longer naming an assumption it rests on, makes
    it look as if that was what had been tested. A new hypothesis that takes
    the place of the old one does not.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: Up to two WARNINGs per hypothesis: one if it was
            reworded, and one if assumptions were dropped.
    """
    findings: list[Finding] = []
    for hid, hypothesis in each(graph, "hypothesis", only):
        decided = tests_decided(
            graph, hid, links.ids(graph, ("hypothesis", hid), "~hypothesis_ids", "prediction")
        )
        before = {pid: graph.predictions[pid].grounds[hid] for pid in decided}
        for pid, then in before.items():
            if then["statement"] != hypothesis.statement:
                findings.append(Finding(
                    Severity.WARNING,
                    f"hypotheses/{hid}",
                    f"Reworded after {pid} was decided. It said {_brief(then['statement'], 200)}. "
                    f"What was not tested as it now reads belongs in a hypothesis of its own",
                ))
                break
        dropped = {
            aid: pid for pid, then in reversed(before.items())
            for aid in then["assumptions"] if aid not in hypothesis.assumptions
        }
        if dropped:
            findings.append(Finding(
                Severity.WARNING,
                f"hypotheses/{hid}",
                "No longer names " + ", ".join(
                    f"{aid}, which it rested on when {dropped[aid]} was decided"
                    for aid in sorted(dropped)
                ),
            ))
    return findings


@reads(prediction=("observations",))
def validate_prediction_novelty(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag novel predictions made after the observations they are judged by.

    The dates decide where they differ (``Prediction.created`` and
    ``Observation.date``), and the order of registration where they do not.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per ``NOVEL_PREDICTION`` with such
            observations.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.evidence_kind != EvidenceKind.NOVEL_PREDICTION:
            continue
        earlier = sorted(
            obs.id for obs in standing_observations(graph, pred) if _preceded(obs, pred)
        )
        if earlier:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"Marked as a novel prediction, but registered after {', '.join(earlier)}: "
                f"set evidence_kind to retrodiction, or created to when it was made",
            ))
    return findings


@reads(prediction=("observations",))
def validate_uncited_observations(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag decisions that leave out some of the evidence on record.

    Applies to predictions whose rationale cites something. Observations
    recorded after the decision count too: it was made without them.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per decision, naming the observations.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        rationale = pred.adjudication_rationale
        if pred.status not in ADJUDICATED or rationale is None or not rationale.evidence_refs:
            continue
        cited = cited_ids(rationale)
        ignored = sorted(
            obs.id for obs in standing_observations(graph, pred) if obs.id not in cited
        )
        if ignored:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"The adjudication does not mention other evidence on this "
                f"prediction: {', '.join(ignored)}",
            ))
    return findings


@reads(prediction=())
def validate_withdrawn_observations(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag predictions that observations have been taken away from.

    An observation that turns out to be wrong should be ``retracted``, which
    keeps it on record. Removing or unlinking it leaves a gap.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per prediction, naming the observations.
    """
    return [
        Finding(
            Severity.WARNING,
            f"predictions/{pid}",
            f"Evidence was taken away: {', '.join(sorted(pred.withdrawn_observations))} "
            f"used to bear on this prediction. To take back an observation, "
            f"mark it as retracted",
        )
        for pid, pred in each(graph, "prediction", only) if pred.withdrawn_observations
    ]


@reads(analysis=())
def validate_result_provenance(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag analysis results that do not say which code produced them.

    Severity: INFO.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One INFO per result without ``last_result_sha``.
    """
    return [
        Finding(
            Severity.INFO,
            f"analyses/{anid}",
            "Result was recorded without saying which version of the code gave it (git_sha): "
            "it may not be possible to reproduce it",
        )
        for anid, analysis in each(graph, "analysis", only)
        if analysis.last_result is not None and not analysis.last_result_sha
    ]


# ── Private helpers ───────────────────────────────────────────────


def _holds(graph: EpistemicGraphPort, aid: str) -> bool:
    """Whether an assumption is still upheld."""
    assumption = graph.assumptions.get(aid)
    return assumption is not None and assumption.status not in {
        AssumptionStatus.QUESTIONED, AssumptionStatus.FALSIFIED,
    }


def _preceded(obs: Observation, pred: Prediction) -> bool:
    """Whether an observation was there before the prediction was made."""
    if pred.created is not None and pred.created != obs.date:
        return obs.date < pred.created
    return (
        pred.sequence is not None and obs.sequence is not None
        and obs.sequence < pred.sequence
    )


def _brief(value: object, longest: int = 60) -> str:
    """Show a value in a few words."""
    if value in (None, [], ""):
        return "empty"
    text = repr(value)
    return text if len(text) <= longest else f"{text[:longest - 3]}..."


VALIDATORS = (
    validate_verdict_against_numbers,
    validate_observed_against_observations,
    validate_refutation_consequences,
    validate_refuted_assumption_tests,
    validate_terms_after_evidence,
    validate_hypothesis_after_verdicts,
    validate_prediction_novelty,
    validate_uncited_observations,
    validate_withdrawn_observations,
    validate_result_provenance,
)
"""The rules in this module, in the order their findings are reported."""

__all__ = ["FAR", "NEAR", "VALIDATORS"]
