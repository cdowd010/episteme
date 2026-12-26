"""Validation rules on whether predictions were judged fairly.

Does the verdict match the numbers? Were the terms fixed before the evidence
arrived? Is all of the evidence still there, and accounted for? And once a
prediction is refuted, does anything it rested on give way?

Each function is pure: (EpistemicGraph) -> list[Finding]. None of them says
that a decision is wrong, only what does not add up without an explanation.
"""
from __future__ import annotations

from . import links
from .criteria import (
    FAR, NEAR, checkable, compare, describe_predicted, divided, found_again, observed_conflict,
    outcome, outcomes,
)
from .evidence import (
    ADJUDICATED, SETTLED, changed_terms, cited_ids, standing_observations, tests_decided,
)
from .model import Observation, Prediction
from .ports import EpistemicGraphPort
from .reviews import counts, reviews_of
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


@reads(prediction=("observations",))
def validate_verdict_against_numbers(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag verdicts that what was observed speaks against, or does not settle.

    A range is compared with the observed value, and so are true and false.
    Numbers are compared only when at least one of them has an uncertainty.
    Each observation is looked at as well, whether the verdict cites it or
    not. There may be good reasons to decide otherwise, such as an asymmetric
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
            confirmed or refuted when it is too close to call. Also if only
            one of its observations says so. Inconclusive is right when the
            observations lie on both sides.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        if pred.status not in ADJUDICATED:
            continue
        said = _unchecked(pred) or _spoken_against(graph, pred)
        if said:
            textual = isinstance(pred.predicted, str) and not any(map(str.isdigit, pred.predicted))
            findings.append(Finding(
                Severity.INFO if textual else Severity.WARNING, f"predictions/{pid}",
                f"{pred.status.value} prediction, but {said}",
            ))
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


@reads(prediction=("~prediction",))
def validate_what_reviewers_found(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag reviews that agree with a verdict, but not with the value it goes by.

    A reviewer who gets another number and agrees all the same has found
    something out that is easily lost in the note.

    Severity: WARNING if the verdict would not hold for what they found. INFO
    if it would.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One per such review of a verdict as it is now.
    """
    findings: list[Finding] = []
    for pid, pred in each(graph, "prediction", only):
        for review in reviews_of(graph, "prediction", pid):
            if not review.agrees or review.found is None or not counts(pred, review):
                continue
            theirs = compare(pred, review.found, pred.observed_uncertainty)
            fails = theirs is not None and theirs.met is (pred.status == PredictionStatus.REFUTED)
            if fails or found_again(pred, review.found) is False:
                findings.append(Finding(
                    Severity.WARNING if fails else Severity.INFO,
                    f"predictions/{pid}",
                    f"{review.by or 'Someone'} agrees that it is {pred.status.value}, but found "
                    f"{_brief(review.found)}, not {_brief(pred.observed)} ({review.id})"
                    + (f": {theirs.text}" if fails else ""),
                ))
    return findings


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

    Severity: WARNING. INFO if the rationale puts the ``fault`` elsewhere,
    which is then for reviewers to agree with or not.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One per such prediction, naming the premises.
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
            fault = pred.adjudication_rationale and pred.adjudication_rationale.fault
            answer = (
                f"the {fault.value} is held to be at fault" if fault
                else "retract or revise a hypothesis, or question an assumption"
            )
            findings.append(Finding(
                Severity.INFO if fault else Severity.WARNING,
                f"predictions/{pid}",
                f"refuted prediction, but everything it follows from is still upheld "
                f"({premises}): {answer}",
            ))
    return findings


@reads(hypothesis=(
    f"{links.EARLIER}:", f"{links.EARLIER}.~hypothesis_ids:id,status,sequence,grounds",
    "~hypothesis_ids:status,evidence_kind",
))
def validate_reworded_hypotheses(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Finding]:
    """Flag hypotheses that replaced one that was tested, and have not been tested themselves.

    Whoever words a hypothesis anew once a test is decided knows what it has
    to fit. So the tests of the earlier wording do not count for it, however
    small the difference. Only a new prediction whose outcome nobody knew does.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: One WARNING per ACTIVE hypothesis that took the place
            of another one after a verdict on it, and has no novel prediction
            with a verdict of its own.
    """
    findings: list[Finding] = []
    for hid, hypothesis in each(graph, "hypothesis", only):
        if hypothesis.status != HypothesisStatus.ACTIVE:
            continue
        earlier = sorted(links.ids(graph, ("hypothesis", hid), links.EARLIER, "hypothesis") - {hid})
        if not earlier or any(
            graph.predictions[pid].status in SETTLED
            and graph.predictions[pid].evidence_kind == EvidenceKind.NOVEL_PREDICTION
            for pid in links.ids(graph, ("hypothesis", hid), "~hypothesis_ids", "prediction")
        ):
            continue
        tests = list(dict.fromkeys(
            pid for old in earlier for pid in tests_decided(
                graph, old, links.ids(graph, ("hypothesis", old), "~hypothesis_ids", "prediction")
            ) if graph.predictions[pid].status in SETTLED
        ))
        if tests:
            shown = ", ".join(tests[:5]) + (f" and {len(tests) - 5} more" if len(tests) > 5 else "")
            findings.append(Finding(
                Severity.WARNING,
                f"hypotheses/{hid}",
                f"It took the place of {', '.join(earlier)} once {shown} had been decided, and has "
                f"not been tested since: predict something from it that nobody knows yet, and test that",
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
    it look as if that was what had been tested, and other
    ``refutation_criteria`` as if it had passed. A new hypothesis that takes
    the place of the old one does not.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.
        only: Only these records, or ``None`` for all of them (see ``scope.each``).

    Returns:
        list[Finding]: Up to three WARNINGs per hypothesis: one if it was
            reworded, one if what would refute it was, and one if assumptions
            were dropped.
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
        for pid, then in before.items():
            criteria = then.get("refutation_criteria")
            if criteria and criteria != hypothesis.refutation_criteria:
                findings.append(Finding(
                    Severity.WARNING,
                    f"hypotheses/{hid}",
                    f"What would refute it was changed after {pid} was decided. "
                    f"It said {_brief(criteria, 200)}",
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


def _unchecked(pred: Prediction) -> str | None:
    """Say why nothing could be compared with a prediction that claims to be decided."""
    if pred.status == PredictionStatus.INCONCLUSIVE or outcome(pred) is not None:
        return None
    if isinstance(pred.predicted, str):
        return "nothing could check this verdict, because what was predicted is text"
    if checkable(pred) and pred.observed is not None:
        return (
            f"nothing could check this verdict: {_brief(pred.observed)} cannot be compared with "
            f"the predicted {describe_predicted(pred.predicted, pred.predicted_uncertainty)}. "
            f"Set observed to the value that is meant"
        )
    return None


def _spoken_against(graph: EpistemicGraphPort, pred: Prediction) -> str | None:
    """Say what speaks against a verdict: the value it gives, or else an observation."""
    result = outcome(pred)
    refuted = pred.status == PredictionStatus.REFUTED
    if result is not None:
        if result.met is None and pred.status in _FIRM:
            return f"{result.text}. That is what 'inconclusive' is for"
        if result.met is refuted and not (
            pred.status == PredictionStatus.INCONCLUSIVE and divided(graph, pred)
        ):
            return result.text
    if pred.status in _FIRM:
        for oid, found in outcomes(graph, pred).items():
            if found.met is refuted:
                return f"{oid} says otherwise: {found.text}"
    return None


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
    validate_what_reviewers_found,
    validate_refutation_consequences,
    validate_reworded_hypotheses,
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
