"""Content-addressed evidence, and judging when a result has gone stale.

Both questions come down to the same thing: has something changed since a
conclusion was drawn from it? The answer comes from comparing content
recorded at the time with content now, not from guessing by timestamps, which
cannot tell two changes on the same day apart.

Pure functions. No I/O.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from .codec import content_hash
from .errors import BrokenReferenceError
from .model import AdjudicationRationale, Analysis, Observation, Parameter
from .types import ParameterId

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
    "evidence_drift",
    "evidence_ref",
    "parameter_snapshot",
    "pin_evidence",
    "stale_parameters",
]
