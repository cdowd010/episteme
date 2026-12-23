"""Rules for sessions in which an agent keeps the record of its own work.

A person who rewords a prediction after the fact gets a warning, and is
trusted to have a reason. An agent is refused: what it says about its own work
should not have to be taken on trust, and there is always another way to do
the same thing that keeps the record intact.

Pure functions. The gateway applies them to every mutation, those within a
batch included.
"""
from __future__ import annotations

from collections.abc import Mapping

from ._gateway_catalog import RESOURCE_SPECS
from ._gateway_results import Mutation
from ..epistemic.evidence import (
    ADJUDICATED,
    changed_terms,
    cited_ids,
    evidence_changes,
    has_evidence,
)
from ..epistemic.model import Analysis, Observation, Prediction
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import MeasurementRegime, ObservationStatus, PredictionStatus

RESULT_ALONE = "Use record_run to record a result, together with the observation it gave"
"""Why an agent may not record the result of an analysis on its own."""


def objection(
    before: EpistemicGraphPort,
    after: EpistemicGraphPort,
    mutation: Mutation,
    identifier: str,
) -> str | None:
    """Say why an agent may not make a change, or ``None`` if it may.

    Args:
        before: The graph without the change.
        after: The graph with the change.
        mutation: What was asked for.
        identifier: ID of the entity concerned.

    Returns:
        str | None: What is wrong, and what to do instead.
    """
    if mutation.resource == "acceptance":
        return "Whether a finding can stay as it is, is for a person to decide. Report it to one"
    forged = _claims_authorship(mutation)
    if forged:
        return forged
    judge = _JUDGES.get(mutation.resource)
    if judge is None:
        return None
    collection = RESOURCE_SPECS[mutation.resource].collection_attr
    return judge(
        after,
        getattr(before, collection).get(identifier),
        getattr(after, collection).get(identifier),
        mutation.payload,
    )


def _claims_authorship(mutation: Mutation) -> str | None:
    """Object to a payload that says who wrote it."""
    *parents, leaf = RESOURCE_SPECS[mutation.resource].author_path or ("",)
    payload: object = mutation.payload
    for name in parents:
        payload = payload.get(name) if isinstance(payload, Mapping) else None
    if isinstance(payload, Mapping) and leaf in payload:
        return f"Leave out {leaf!r}: it is filled in from the session's agent_id (--agent-id)"
    return None


def _judge_prediction(
    graph: EpistemicGraphPort,
    old: Prediction | None,
    new: Prediction | None,
    payload: Mapping[str, object],
) -> str | None:
    if new is None:
        if has_evidence(old):
            return (
                f"Prediction {old.id} has evidence, so it stays on record. "
                f"Register a replacement with 'supersedes' set to it"
            )
        return None
    if "created" in payload:
        return (
            "Leave out 'created': it is filled in with today's date. For a prediction made "
            "earlier, elsewhere, set evidence_kind to 'retrodiction' and cite its 'source'"
        )
    reworded = changed_terms(new)
    if reworded and reworded != (changed_terms(old) if old else {}):
        return (
            f"Prediction {new.id} has evidence, so {', '.join(sorted(reworded))} can no longer "
            f"be changed. Register a replacement with 'supersedes' set to it"
        )
    if old and old.status == PredictionStatus.REFUTED and new.status == PredictionStatus.PENDING:
        known = cited_ids(old.adjudication_rationale) if old.adjudication_rationale else set()
        if not _standing(graph, new) - known:
            return (
                f"Prediction {new.id} was refuted. Record new evidence that bears on it "
                f"before reopening it"
            )
    if new.status in ADJUDICATED:
        return _judge_adjudication(graph, old, new)
    return None


def _judge_adjudication(
    graph: EpistemicGraphPort, old: Prediction | None, new: Prediction
) -> str | None:
    """Object to a verdict without a reason, or without evidence behind it."""
    decided = old is None or old.status != new.status
    reasoned = old is None or old.adjudication_rationale != new.adjudication_rationale
    if not decided and not reasoned:
        return None
    rationale = new.adjudication_rationale
    if rationale is None or not rationale.text.strip() or (
        decided and not reasoned and old.status in ADJUDICATED
    ):
        return (
            f"Say why {new.id} is {new.status.value}: use `set` with 'status' and an "
            f"'adjudication_rationale' ({{\"text\": ..., \"evidence_refs\": [observation IDs]}}) "
            f"in one call"
        )
    if new.measurement_regime == MeasurementRegime.UNMEASURED:
        return None if rationale.evidence_refs else (
            "Name what the decision rests on in 'evidence_refs'"
        )
    if not cited_ids(rationale) & _standing(graph, new):
        available = ", ".join(sorted(_standing(graph, new)))
        return (
            f"The decision on {new.id} has to rest on observations: cite at least one in "
            f"'evidence_refs' ({available})" if available else
            f"No observation bears on {new.id} yet. Record one, with 'predictions' "
            f"naming it, before deciding"
        )
    return None


def _judge_observation(
    graph: EpistemicGraphPort,
    old: Observation | None,
    new: Observation | None,
    payload: Mapping[str, object],
) -> str | None:
    if old is None:
        if new.status != ObservationStatus.PRELIMINARY:
            return "An observation starts out as preliminary. Leave out 'status'"
        return None
    if not old.predictions:
        return None
    instead = "To take it back, use `transition` to 'retracted' or 'disputed'"
    if new is None or not old.predictions <= new.predictions:
        return (
            f"Observation {old.id} bears on {', '.join(sorted(old.predictions))}, "
            f"so it stays on record. {instead}"
        )
    edited = evidence_changes(old, new)
    if edited:
        return (
            f"Observation {old.id} is evidence, so {', '.join(edited)} can no longer be "
            f"changed. {instead}, and register a corrected one"
        )
    return None


def _judge_analysis(
    graph: EpistemicGraphPort,
    old: Analysis | None,
    new: Analysis | None,
    payload: Mapping[str, object],
) -> str | None:
    if new is None:
        if old.last_result is not None:
            return f"Analysis {old.id} has been run, so it stays on record"
        return None
    if any(name.startswith("last_result") for name in payload):
        return RESULT_ALONE
    return None


def _standing(graph: EpistemicGraphPort, prediction: Prediction) -> set[str]:
    """Return the observations on a prediction that have not been retracted."""
    return {
        oid for oid in prediction.observations
        if graph.observations[oid].status != ObservationStatus.RETRACTED
    }


_JUDGES = {
    "prediction": _judge_prediction,
    "observation": _judge_observation,
    "analysis": _judge_analysis,
}

__all__ = ["RESULT_ALONE", "objection"]
