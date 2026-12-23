"""Validation rules on whether predictions were judged fairly.

Does the verdict match the numbers? Were the terms fixed before the evidence
arrived? Is all of the evidence still there, and accounted for? And once a
prediction is refuted, does anything it rested on give way?

Each function is pure: (EpistemicGraph) -> list[Finding]. None of them says
that a decision is wrong, only what does not add up without an explanation.
"""
from __future__ import annotations

from .evidence import ADJUDICATED, as_number, changed_terms, cited_ids, deviation
from .model import Observation, Prediction
from .ports import EpistemicGraphPort
from .types import (
    AssumptionStatus,
    EvidenceKind,
    Finding,
    HypothesisStatus,
    ObservationStatus,
    PredictionStatus,
    Severity,
)

FAR = 3.0
"""Distance, in combined uncertainties, beyond which numbers disagree."""

NEAR = 2.0
"""Distance, in combined uncertainties, within which numbers agree."""

_ROUNDING = 0.01
"""Relative difference allowed between an observation and a quoted value."""


def validate_verdict_against_numbers(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag verdicts that the predicted and observed values speak against.

    Numbers are only compared when at least one of them has an uncertainty.
    There may be good reasons to decide otherwise, such as an asymmetric
    error or a one-sided prediction, which is why this does not block.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.

    Returns:
        list[Finding]: One WARNING per confirmed prediction more than ``FAR``
            uncertainties away from what was observed, per refuted one less
            than ``NEAR`` away, and per yes-or-no prediction whose verdict is
            the opposite of its outcome.
    """
    findings: list[Finding] = []
    for pid, pred in graph.predictions.items():
        confirmed = pred.status == PredictionStatus.CONFIRMED
        if not confirmed and pred.status != PredictionStatus.REFUTED:
            continue
        distance = deviation(pred)
        if isinstance(pred.predicted, bool) and isinstance(pred.observed, bool):
            contradicted = confirmed != (pred.predicted == pred.observed)
            why = "are " + ("the same" if pred.predicted == pred.observed else "opposites")
        elif distance is not None:
            contradicted = distance > FAR if confirmed else distance < NEAR
            why = f"are {distance:.1f} combined uncertainties apart"
        else:
            continue
        if contradicted:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"{pred.status.value} prediction, but predicted "
                f"{_with_uncertainty(pred.predicted, pred.predicted_uncertainty)} and observed "
                f"{_with_uncertainty(pred.observed, pred.observed_uncertainty)} {why}",
            ))
    return findings


def validate_observed_against_observations(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag an ``observed`` value that the linked observations do not support.

    ``observed`` is the value distilled from the observations, so it should
    lie between the lowest and the highest of them, give or take their
    uncertainties and rounding.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.

    Returns:
        list[Finding]: One WARNING per prediction with such a value.
    """
    findings: list[Finding] = []
    for pid, pred in graph.predictions.items():
        observed = as_number(pred.observed)
        if observed is None:
            continue
        measured = [
            (value, as_number(obs.uncertainty) or 0.0)
            for obs in _standing_observations(graph, pred)
            if (value := as_number(obs.value)) is not None
        ]
        if not measured:
            continue
        rounding = _ROUNDING * max(abs(value) for value, _ in measured)
        low = min(value - uncertainty for value, uncertainty in measured) - rounding
        high = max(value + uncertainty for value, uncertainty in measured) + rounding
        if not low <= observed <= high:
            values = ", ".join(f"{value}" for value in sorted(value for value, _ in measured))
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"observed is {pred.observed}, but the linked observations say {values}",
            ))
    return findings


def validate_refutation_consequences(graph: EpistemicGraphPort) -> list[Finding]:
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

    Returns:
        list[Finding]: One WARNING per such prediction, naming the premises.
    """
    findings: list[Finding] = []
    for pid, pred in graph.predictions.items():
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


def validate_refuted_assumption_tests(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag assumptions that are still upheld although a test of them failed.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.

    Returns:
        list[Finding]: One WARNING per ACTIVE assumption with a REFUTED
            prediction that tests it.
    """
    findings: list[Finding] = []
    for aid, assumption in graph.assumptions.items():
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


def validate_terms_after_evidence(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag predictions reworded after there was evidence to judge them by.

    Covers what is claimed (such as ``predicted``), by what standard it is
    judged (such as ``refutation_criteria``), and what it follows from.
    Changing any of these with the outcome in sight makes a prediction easier
    to confirm. A new prediction that ``supersedes`` the old one does not.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.

    Returns:
        list[Finding]: One WARNING per prediction, with the old and new values.
    """
    findings: list[Finding] = []
    for pid, pred in graph.predictions.items():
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


def validate_prediction_novelty(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag novel predictions made after the observations they are judged by.

    The dates decide where they differ (``Prediction.created`` and
    ``Observation.date``), and the order of registration where they do not.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.

    Returns:
        list[Finding]: One WARNING per ``NOVEL_PREDICTION`` with such
            observations.
    """
    findings: list[Finding] = []
    for pid, pred in graph.predictions.items():
        if pred.evidence_kind != EvidenceKind.NOVEL_PREDICTION:
            continue
        earlier = sorted(
            obs.id for obs in _standing_observations(graph, pred) if _preceded(obs, pred)
        )
        if earlier:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"Marked as a novel prediction, but registered after {', '.join(earlier)}: "
                f"set evidence_kind to retrodiction, or created to when it was made",
            ))
    return findings


def validate_uncited_observations(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag decisions that leave out some of the evidence on record.

    Applies to predictions whose rationale cites something. Observations
    recorded after the decision count too: it was made without them.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.

    Returns:
        list[Finding]: One WARNING per decision, naming the observations.
    """
    findings: list[Finding] = []
    for pid, pred in graph.predictions.items():
        rationale = pred.adjudication_rationale
        if pred.status not in ADJUDICATED or rationale is None or not rationale.evidence_refs:
            continue
        cited = cited_ids(rationale)
        ignored = sorted(
            obs.id for obs in _standing_observations(graph, pred) if obs.id not in cited
        )
        if ignored:
            findings.append(Finding(
                Severity.WARNING,
                f"predictions/{pid}",
                f"The adjudication does not mention other evidence on this "
                f"prediction: {', '.join(ignored)}",
            ))
    return findings


def validate_withdrawn_observations(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag predictions that observations have been taken away from.

    An observation that turns out to be wrong should be ``retracted``, which
    keeps it on record. Removing or unlinking it leaves a gap.

    Severity: WARNING.

    Args:
        graph: The epistemic graph to validate.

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
        for pid, pred in graph.predictions.items() if pred.withdrawn_observations
    ]


def validate_result_provenance(graph: EpistemicGraphPort) -> list[Finding]:
    """Flag analysis results that do not say which code produced them.

    Severity: INFO.

    Args:
        graph: The epistemic graph to validate.

    Returns:
        list[Finding]: One INFO per result without ``last_result_sha``.
    """
    return [
        Finding(
            Severity.INFO,
            f"analyses/{anid}",
            "Result was recorded without the commit of the code (git_sha): "
            "it may not be possible to reproduce it",
        )
        for anid, analysis in graph.analyses.items()
        if analysis.last_result is not None and not analysis.last_result_sha
    ]


# ── Private helpers ───────────────────────────────────────────────


def _standing_observations(graph: EpistemicGraphPort, pred: Prediction) -> list[Observation]:
    """Return the observations that bear on a prediction and are not retracted."""
    return [
        graph.observations[oid] for oid in sorted(pred.observations)
        if oid in graph.observations
        and graph.observations[oid].status != ObservationStatus.RETRACTED
    ]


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


def _with_uncertainty(value: object, uncertainty: object) -> str:
    return f"{value}" if uncertainty is None else f"{value} ± {uncertainty}"


def _brief(value: object) -> str:
    """Show a value in a few words."""
    if value in (None, [], ""):
        return "empty"
    text = repr(value)
    return text if len(text) <= 60 else f"{text[:57]}..."


VALIDATORS = (
    validate_verdict_against_numbers,
    validate_observed_against_observations,
    validate_refutation_consequences,
    validate_refuted_assumption_tests,
    validate_terms_after_evidence,
    validate_prediction_novelty,
    validate_uncited_observations,
    validate_withdrawn_observations,
    validate_result_provenance,
)
"""The rules in this module, in the order their findings are reported."""

__all__ = ["FAR", "NEAR", "VALIDATORS"]
