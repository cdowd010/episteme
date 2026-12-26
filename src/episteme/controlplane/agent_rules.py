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
from ..epistemic import links
from ..epistemic.codec import COLLECTIONS
from ..epistemic.criteria import (
    checkable, describe_predicted, divided, observed_conflict, outcome,
)
from ..epistemic.evidence import (
    ADJUDICATED,
    changed_terms,
    cited_ids,
    evidence_changes,
    has_evidence,
    tests_decided,
)
from ..epistemic.model import Analysis, Hypothesis, Observation, Prediction, Review
from ..epistemic.ports import GraphReader
from ..epistemic.reviews import TARGETS, objections
from ..epistemic.types import MeasurementRegime, ObservationStatus, PredictionStatus

RESULT_ALONE = (
    "Use record_run to record a result, together with the observation it gave. "
    "It is a verb of `apply` as well"
)
"""Why an agent may not record the result of an analysis on its own."""

HAS_TO_SAY = {"prediction": frozenset({"evidence_kind"})}
"""Fields that an agent has to fill in although they have a default."""


def objection(
    before: GraphReader,
    after: GraphReader,
    mutation: Mutation,
    identifier: str,
    agent: str | None,
) -> str | None:
    """Say why an agent may not make a change, or ``None`` if it may.

    Args:
        before: The graph without the change.
        after: The graph with the change.
        mutation: What was asked for.
        identifier: ID of the entity concerned.
        agent: Who is asking.

    Returns:
        str | None: What is wrong, and what to do instead.
    """
    if mutation.resource == "acceptance":
        return "Whether a finding can stay as it is, is for a person to decide. Report it to one"
    forged = _claims_authorship(mutation)
    if forged:
        return forged
    if mutation.resource == "review":
        return _judge_review(
            before.reviews.get(identifier), after.reviews.get(identifier), agent
        )
    if mutation.verb == "remove" and mutation.resource in TARGETS:
        raised = [review.id for review in objections(before, mutation.resource, identifier)]
        if raised:
            return (
                f"Someone objects to {identifier} ({', '.join(raised)}), so it stays on record. "
                f"If they are right, use `transition`"
            )
    judge = _JUDGES.get(mutation.resource)
    if judge is None:
        return None
    collection = COLLECTIONS[mutation.resource]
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
    graph: GraphReader,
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
    if old is None and payload.get("evidence_kind") is None:
        return (
            "Say with 'evidence_kind' what was known when this was written: 'novel_prediction' if "
            "nobody had seen the outcome, 'retrodiction' if the data or the result was there "
            "already, 'fit_consistency' if something was tuned to it"
        )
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
    if old and old.status == PredictionStatus.REFUTED != new.status and not _too_close(new):
        known = cited_ids(old.adjudication_rationale) if old.adjudication_rationale else set()
        if not _standing(graph, new) - known:
            return (
                f"Prediction {new.id} was refuted. Record new evidence that bears on it "
                f"before deciding otherwise"
            )
    if new.status in ADJUDICATED:
        return _judge_adjudication(graph, old, new)
    return None


def _judge_hypothesis(
    graph: GraphReader,
    old: Hypothesis | None,
    new: Hypothesis | None,
    payload: Mapping[str, object],
) -> str | None:
    if old is None or new is None:
        return None
    changed = [
        name for name in ("statement", "refutation_criteria")
        if getattr(old, name) and getattr(old, name) != getattr(new, name)
    ]
    if not changed:
        return None
    decided = tests_decided(
        graph, new.id, links.ids(graph, ("hypothesis", new.id), "~hypothesis_ids", "prediction")
    )
    if not decided:
        return None
    return (
        f"{', '.join(decided[:5])} said something about hypothesis {new.id} as it is worded, so "
        f"its {' and '.join(changed)} can no longer be changed. Register the new wording as a "
        f"hypothesis of its own, then set the status of {new.id} to 'revised' and its "
        f"'superseded_by' to the new one"
    )


def _judge_adjudication(
    graph: GraphReader, old: Prediction | None, new: Prediction
) -> str | None:
    """Object to a verdict without a reason or evidence, or against the outcome."""
    decided = old is None or old.status != new.status
    reasoned = old is None or old.adjudication_rationale != new.adjudication_rationale
    remeasured = old is not None and (
        old.observed, old.observed_uncertainty) != (new.observed, new.observed_uncertainty)
    if not decided and not reasoned and not remeasured:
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
    conflict = observed_conflict(graph, new)
    if conflict:
        return (
            f"The verdict on {new.id} has to give what was observed as its evidence does: "
            f"{conflict}. Leave out 'observed' and 'observed_uncertainty' to take them from a "
            f"single observation, or record the value you mean as an observation"
        )
    return _against_outcome(graph, new)


def _against_outcome(graph: GraphReader, prediction: Prediction) -> str | None:
    """Object to a verdict that the prediction's own terms speak against, or cannot check.

    A prediction that failed may be called stressed only if it said beforehand
    what would count as that, and inconclusive only if some of the evidence
    says that it did not fail.
    """
    result = outcome(prediction)
    if prediction.status == PredictionStatus.INCONCLUSIVE and (
        result is None or divided(graph, prediction)
    ):
        return None
    if result is None and checkable(prediction) and prediction.observed is not None:
        claim = describe_predicted(prediction.predicted, prediction.predicted_uncertainty)
        return (
            f"Say in 'observed' which value the verdict on {prediction.id} goes by: "
            f"{prediction.observed!r} cannot be compared with the predicted {claim}"
        )
    if result is None or result.met is None:
        return None
    if result.met:
        if prediction.status != PredictionStatus.REFUTED:
            return None
        instead = "confirmed"
    else:
        lenient = bool(prediction.stress_criteria)
        if prediction.status == PredictionStatus.REFUTED or (
            lenient and prediction.status == PredictionStatus.STRESSED
        ):
            return None
        instead = "refuted" + (", or to stressed if its stress_criteria say so" if lenient else "")
    return (
        f"{prediction.id} cannot be {prediction.status.value}: {result.text}. "
        f"Set it to {instead}"
    )


def _too_close(prediction: Prediction) -> bool:
    """Whether a verdict only admits that the outcome does not settle it."""
    result = outcome(prediction)
    return (
        prediction.status == PredictionStatus.INCONCLUSIVE
        and result is not None and result.met is None
    )


def _judge_review(old: Review, new: Review | None, agent: str | None) -> str | None:
    """Object to closing or rewriting what someone else said."""
    if new is None:
        return f"Review {old.id} stays on record. Whoever gave it can withdraw it"
    if old.by == agent:
        return None if old.reply == new.reply else (
            "The reply is for whoever your review concerns. Say more in the 'note'"
        )
    if (old.note, old.found, old.status) != (new.note, new.found, new.status):
        return (
            f"Only {old.by!r}, who gave it, or a person can change or withdraw review {old.id}. "
            f"You can answer it: `set` its 'reply'"
        )
    if old.reply is not None and old.reply != new.reply and old.replied_by != agent:
        return f"{old.replied_by or 'Someone'} replied to {old.id} already. Leave that as it is"
    return None


def _judge_observation(
    graph: GraphReader,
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
    instead = (
        "If it is wrong, or linked to the wrong prediction, use `transition` to 'retracted', "
        "and register a corrected one"
    )
    if new is None or not old.predictions <= new.predictions:
        return (
            f"Observation {old.id} bears on {', '.join(sorted(old.predictions))}, "
            f"so it stays on record. {instead}"
        )
    edited = evidence_changes(old, new)
    if edited:
        return (
            f"Observation {old.id} is evidence, so {', '.join(edited)} can no longer be "
            f"changed. {instead}"
        )
    return None


def _judge_analysis(
    graph: GraphReader,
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


def _standing(graph: GraphReader, prediction: Prediction) -> set[str]:
    """Return the observations on a prediction that have not been retracted."""
    return {
        oid for oid in prediction.observations
        if graph.observations[oid].status != ObservationStatus.RETRACTED
    }


_JUDGES = {
    "hypothesis": _judge_hypothesis,
    "prediction": _judge_prediction,
    "observation": _judge_observation,
    "analysis": _judge_analysis,
}

__all__ = ["HAS_TO_SAY", "RESULT_ALONE", "objection"]
