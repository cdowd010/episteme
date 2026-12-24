"""Whether conclusions still match what they were drawn from.

Has the evidence changed since it was cited? Was the prediction reworded once
its evidence was in? Is a result out of date? These come down to the same
thing: comparing content recorded at the time with content now. Timestamps
cannot answer them, because they do not tell two changes on the same day apart.

Also how far a prediction is from what was observed, in units of uncertainty.

Pure functions. No I/O.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from math import hypot, isfinite
from typing import TYPE_CHECKING

from .codec import content_hash, serialize_value
from .errors import BrokenReferenceError
from .model import AdjudicationRationale, Analysis, Hypothesis, Observation, Parameter, Prediction
from .types import (
    ConfidenceTier, EvidenceKind, HypothesisStatus, ObservationStatus, ParameterId,
    PredictionStatus,
)

if TYPE_CHECKING:
    from .ports import EpistemicGraphPort

_PIN = "@sha256:"

# What makes a piece of evidence *that* evidence. Links, status, notes and
# tags are left out: they change as the graph grows without the measurement
# itself changing.
_EVIDENTIAL_FIELDS: dict[type, tuple[str, ...]] = {
    Observation: (
        "id", "description", "value", "date", "uncertainty",
        "systematic_uncertainty", "methodology", "experiment", "source",
    ),
    Analysis: (
        "id", "command", "path", "last_result", "last_result_sha", "last_result_date",
    ),
}

_TERMS = (
    "observable", "predicted", "predicted_uncertainty", "specification",
    "refutation_criteria", "stress_criteria", "tier", "evidence_kind", "free_params",
    "measurement_regime", "hypothesis_ids", "tests_assumptions", "conditional_on",
)
"""What a prediction claims, and by what standard it is to be judged."""

_MORE_MODEST = {
    "tier": tuple(member.value for member in (
        ConfidenceTier.FULLY_SPECIFIED, ConfidenceTier.CONDITIONAL, ConfidenceTier.FIT_CHECK,
    )),
    "evidence_kind": tuple(member.value for member in (
        EvidenceKind.NOVEL_PREDICTION, EvidenceKind.RETRODICTION, EvidenceKind.FIT_CONSISTENCY,
    )),
}
"""Terms whose values are ranked, from the strongest claim to the weakest."""

ADJUDICATED = frozenset({
    PredictionStatus.CONFIRMED, PredictionStatus.STRESSED, PredictionStatus.REFUTED,
    PredictionStatus.INCONCLUSIVE,
})
"""Statuses that say what the evidence on a prediction comes to."""

SETTLED = ADJUDICATED - {PredictionStatus.INCONCLUSIVE}
"""Statuses that pass judgement on a prediction."""


def in_play(hypothesis: Hypothesis) -> bool:
    """Whether a hypothesis is still something the project holds or looks into.

    Args:
        hypothesis: The hypothesis.

    Returns:
        bool: ``False`` once it was retracted, or revised and replaced.
    """
    return hypothesis.status != HypothesisStatus.RETRACTED and not (
        hypothesis.status == HypothesisStatus.REVISED and hypothesis.superseded_by
    )


def evidence_ref(entity: Observation | Analysis) -> str:
    """Return a reference that identifies evidence by content, not just name.

    Args:
        entity: The observation or analysis being cited.

    Returns:
        str: ``"<id>@sha256:<digest>"``.
    """
    content = {name: getattr(entity, name) for name in _EVIDENTIAL_FIELDS[type(entity)]}
    return f"{entity.id}{_PIN}{content_hash(content)}"


def pin_evidence(
    graph: EpistemicGraphPort,
    rationale: AdjudicationRationale | None,
) -> AdjudicationRationale | None:
    """Pin any bare entity IDs in a rationale to their current content.

    Args:
        graph: The graph the evidence lives in.
        rationale: The rationale being recorded, or ``None``.

    Returns:
        AdjudicationRationale | None: The rationale with observation and
            analysis IDs replaced by content-addressed references.
            References already carrying a scheme are left as they are.

    Raises:
        BrokenReferenceError: If a reference is neither an observation or
            analysis in the graph nor something with a scheme (``doi:...``).
    """
    if rationale is None:
        return None
    pinned = []
    for ref in rationale.evidence_refs:
        entity = _find_evidence(graph, ref)
        if entity is not None:
            pinned.append(evidence_ref(entity))
        elif ":" in ref:
            pinned.append(ref)
        else:
            raise BrokenReferenceError(
                f"Evidence reference {ref!r} is not an observation or analysis in the "
                f"graph. External evidence needs a scheme, e.g. 'doi:...' or 'sha256:...'"
            )
    return replace(rationale, evidence_refs=pinned)


def evidence_drift(
    graph: EpistemicGraphPort,
    rationale: AdjudicationRationale,
) -> list[str]:
    """Describe cited evidence that no longer matches what was cited.

    Args:
        graph: The graph the evidence lives in.
        rationale: A recorded rationale, with pinned references.

    Returns:
        list[str]: One phrase per reference that has changed or is gone.
            External references cannot be checked and are not reported.
    """
    problems = []
    for ref in rationale.evidence_refs:
        identifier, pin, _digest = ref.partition(_PIN)
        if not pin:
            continue
        entity = _find_evidence(graph, identifier)
        if entity is None:
            problems.append(f"{identifier} is no longer in the graph")
        elif evidence_ref(entity) != ref:
            problems.append(f"{identifier} has changed since it was cited")
    return problems


def cited_ids(rationale: AdjudicationRationale) -> set[str]:
    """Return the IDs of the observations and analyses a rationale cites.

    Args:
        rationale: A rationale, with pinned or bare references.

    Returns:
        set[str]: What each reference names, without its hash. External
            references are returned as they are.
    """
    return {ref.partition(_PIN)[0] for ref in rationale.evidence_refs}


def evidence_changes(before: Observation, after: Observation) -> list[str]:
    """Name the fields that make up an observation's evidence and differ.

    Args:
        before: The observation as it was.
        after: The observation as it is now.

    Returns:
        list[str]: Field names. Links, status, notes and tags do not count.
    """
    return [
        name for name in _EVIDENTIAL_FIELDS[Observation]
        if content_hash(getattr(before, name)) != content_hash(getattr(after, name))
    ]


def prediction_terms(prediction: Prediction) -> dict[str, object]:
    """Return what a prediction claims and how it is to be judged.

    Args:
        prediction: The prediction.

    Returns:
        dict[str, object]: Serialized field values by name.
    """
    return {name: serialize_value(getattr(prediction, name)) for name in _TERMS}


def has_evidence(prediction: Prediction) -> bool:
    """Whether there is, or has been, anything to judge a prediction by.

    Args:
        prediction: The prediction.

    Returns:
        bool: ``True`` from the first linked observation, observed value, or
            adjudication on. Removing the evidence does not undo it.
    """
    return bool(
        prediction.terms_at_evidence is not None
        or prediction.observations
        or prediction.observed is not None
        or prediction.observed_bound is not None
        or prediction.status in ADJUDICATED
    )


def changed_terms(prediction: Prediction) -> dict[str, tuple[object, object]]:
    """Return what a prediction claims differently since its evidence arrived.

    Admitting that the claim was weaker than stated does not count, such as
    calling a novel prediction a retrodiction. The opposite does.

    Args:
        prediction: The prediction.

    Returns:
        dict[str, tuple[object, object]]: The value then and the value now,
            by field name. Empty while there is no evidence.
    """
    then = prediction.terms_at_evidence
    if then is None:
        return {}
    now = prediction_terms(prediction)
    return {
        name: (then[name], now[name])
        for name in _TERMS
        if name in then and then[name] != now[name]
        and content_hash(then[name]) != content_hash(now[name])
        and not _is_more_modest(name, then[name], now[name])
    }


def current_grounds(graph: EpistemicGraphPort, prediction: Prediction) -> dict[str, object]:
    """Return what a prediction's hypotheses say and assume at present.

    Args:
        graph: The graph holding the hypotheses.
        prediction: The prediction.

    Returns:
        dict[str, object]: ``statement`` and ``assumptions`` by hypothesis ID.
    """
    return {
        hid: {
            "statement": graph.hypotheses[hid].statement,
            "assumptions": sorted(graph.hypotheses[hid].assumptions),
        }
        for hid in sorted(prediction.hypothesis_ids) if hid in graph.hypotheses
    }


def tests_decided(graph: EpistemicGraphPort, hid: str, predictions: Iterable[str]) -> list[str]:
    """Return the predictions that were decided on what a hypothesis said then.

    Args:
        graph: The graph holding the predictions.
        hid: ID of the hypothesis.
        predictions: IDs of the predictions that follow from it.

    Returns:
        list[str]: Their IDs, in the order they were registered.
    """
    decided = [graph.predictions[pid] for pid in predictions]
    return [
        pred.id for pred in sorted(decided, key=lambda pred: (pred.sequence or 0, pred.id))
        if hid in pred.grounds
    ]


def deviation(prediction: Prediction) -> float | None:
    """Return how far the observed value is from the predicted one.

    Args:
        prediction: The prediction, with its ``observed`` value.

    Returns:
        float | None: The distance in units of the combined uncertainty. An
            uncertainty that is not given counts as zero, so the real
            distance may be smaller. ``None`` if the values are not numbers,
            or neither uncertainty is given.
    """
    predicted, observed = as_number(prediction.predicted), as_number(prediction.observed)
    uncertainty = hypot(
        as_number(prediction.predicted_uncertainty) or 0.0,
        as_number(prediction.observed_uncertainty) or 0.0,
    )
    if predicted is None or observed is None or uncertainty == 0:
        return None
    return abs(predicted - observed) / uncertainty


def standing_observations(
    graph: EpistemicGraphPort, prediction: Prediction
) -> list[Observation]:
    """Return the observations that bear on a prediction and are not retracted.

    Args:
        graph: The graph holding the observations.
        prediction: The prediction.

    Returns:
        list[Observation]: Sorted by ID.
    """
    return [
        graph.observations[oid] for oid in sorted(prediction.observations)
        if oid in graph.observations
        and graph.observations[oid].status != ObservationStatus.RETRACTED
    ]


def as_number(value: object) -> float | None:
    """Return a value as a number, or ``None`` if it is not a finite one.

    Args:
        value: Any stored value. ``True`` and ``False`` are not numbers.

    Returns:
        float | None: The number.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) else None


def parameter_snapshot(
    graph: EpistemicGraphPort, analysis: Analysis
) -> dict[ParameterId, object]:
    """Record the parameter state an analysis's current result was built on.

    A parameter modified after the result's own date is left out: the state
    it has now is known *not* to be the one the result used. That happens
    when an old run is entered into the graph retrospectively.

    Args:
        graph: The graph holding the parameters.
        analysis: The analysis, with its result fields already set.

    Returns:
        dict[ParameterId, object]: Value, unit, and uncertainty per parameter.
    """
    return {
        pid: _parameter_state(graph.parameters[pid])
        for pid in analysis.uses_parameters
        if pid in graph.parameters
        and not _modified_after_result(graph.parameters[pid], analysis)
    }


def stale_parameters(graph: EpistemicGraphPort, analysis: Analysis) -> set[str]:
    """Return the parameters that make an analysis's last result out of date.

    A parameter counts when its state differs from the one recorded with the
    result. Where no state was recorded (see ``parameter_snapshot``, and
    graph files written before it existed), ``last_modified`` is compared
    with the result date instead.

    Args:
        graph: The graph holding the parameters.
        analysis: The analysis to judge.

    Returns:
        set[str]: Parameter IDs. Empty if the analysis has never been run.
    """
    if analysis.last_result is None and analysis.last_result_date is None:
        return set()
    stale = set()
    for pid in analysis.uses_parameters:
        parameter = graph.parameters.get(pid)
        if parameter is None:
            continue
        if pid in analysis.last_result_parameters:
            recorded = analysis.last_result_parameters[pid]
            if content_hash(recorded) != content_hash(_parameter_state(parameter)):
                stale.add(pid)
        elif _modified_after_result(parameter, analysis):
            stale.add(pid)
    return stale


def _is_more_modest(term: str, then: object, now: object) -> bool:
    """Whether a changed term claims less than it did."""
    if term == "free_params":
        return now > then
    ranked = _MORE_MODEST.get(term)
    return ranked is not None and ranked.index(now) > ranked.index(then)


def _parameter_state(parameter: Parameter) -> dict[str, object]:
    """Return the parts of a parameter that a computation depends on."""
    return {
        "value": parameter.value,
        "unit": parameter.unit,
        "uncertainty": parameter.uncertainty,
    }


def _modified_after_result(parameter: Parameter, analysis: Analysis) -> bool:
    return (
        parameter.last_modified is not None
        and analysis.last_result_date is not None
        and parameter.last_modified > analysis.last_result_date
    )


def _find_evidence(
    graph: EpistemicGraphPort, identifier: str
) -> Observation | Analysis | None:
    return graph.observations.get(identifier) or graph.analyses.get(identifier)


__all__ = [
    "ADJUDICATED",
    "current_grounds",
    "as_number",
    "changed_terms",
    "cited_ids",
    "deviation",
    "evidence_changes",
    "evidence_drift",
    "evidence_ref",
    "has_evidence",
    "in_play",
    "parameter_snapshot",
    "pin_evidence",
    "prediction_terms",
    "stale_parameters",
    "standing_observations",
    "tests_decided",
]
