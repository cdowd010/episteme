"""Working out what one mutation makes of a graph.

A mutation is what was asked for. A step is what comes of it: the new graph,
the values that were replaced, and what the caller should know. Nothing is
committed here, and what several steps come to is for the gateway to judge.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from datetime import date
from pathlib import PurePosixPath

from ._gateway_catalog import RESOURCE_SPECS, ResourceSpec, spec_of
from ._gateway_results import Mutation, Rejected
from ._reading import require_entity
from .agent_rules import RESULT_ALONE, objection
from .scripts import versioned
from ..epistemic.codec import (
    build_entity,
    entity_to_dict,
    get_entity_class,
    normalize_payload,
    serialize_value,
    status_enum_type,
    wrap_lone_items,
)
from ..epistemic.criteria import describe_predicted, observed_in, read_predicted
from ..epistemic.errors import EpistemicError
from ..epistemic.evidence import ADJUDICATED
from ..epistemic.links import outgoing
from ..epistemic.model import Prediction, Review
from ..epistemic.naming import new_id
from ..epistemic.ports import EpistemicGraphPort, FileVersions, PayloadValidator
from ..epistemic.reviews import TARGETS, awaiting_review, parties, reviews_of
from ..epistemic.types import MeasurementRegime, PredictionStatus, Severity

_NO_FIELD = object()

_TAKES = {
    "transition": {"status"}, "remove": set(), "review": {"agrees", "note", "found", "id"},
    "record_result": {"result", "git_sha", "result_date", "parameters"},
}
"""What goes with verbs that take something else than the fields of an entity."""

_REVIEWED = {
    "prediction": (
        "status", "observed", "observed_uncertainty", "observed_bound", "adjudication_rationale",
        "predicted", "predicted_uncertainty",
    ),
    "hypothesis": ("status", "statement"),
    "assumption": ("status", "statement"),
    "discovery": ("status", "title", "summary"),
}
"""What a review is of. If another session changed any of it, the review is a conflict."""


@dataclass(frozen=True)
class Step:
    """One mutation worked out against a graph, but not yet committed.

    Attributes:
        mutation: What was asked for.
        before: The values it replaced. If they differ when the mutation is
            replayed on another graph, someone else changed them meanwhile.
        previous: The graph it was applied to.
        graph: The resulting graph.
        operation: Operation name for the transaction log.
        identifier: ID of the entity affected.
        entity: The entity after the mutation (or before, if removed).
        message: Success message.
        invalidates: Whether it moved an entity into one of its resource's
            ``invalidating_statuses``.
        note: Something the caller should know about how the input was
            read, or ``None``.
    """

    mutation: Mutation
    before: Mapping[str, object]
    previous: EpistemicGraphPort
    graph: EpistemicGraphPort
    operation: str
    identifier: str
    entity: Mapping[str, object]
    message: str
    invalidates: bool = False
    note: str | None = None


class Stepper:
    """Works out steps for one session.

    Args:
        payload_validator: Schema validator for what comes in. ``None`` skips
            schema validation.
        agent_id: Who is using the session. Recorded where an entity has a
            place for its author.
        agent_rules: Whether to hold the session to ``agent_rules.py``.
        files: Where the scripts of the analyses are, to note which version of
            one gave a result. ``None`` leaves that to the caller.
    """

    def __init__(
        self,
        payload_validator: PayloadValidator | None,
        agent_id: str | None,
        agent_rules: bool,
        files: FileVersions | None = None,
    ) -> None:
        self._payload_validator = payload_validator
        self._agent_id = agent_id
        self._agent_rules = agent_rules
        self._files = files
        self._named: set[str] = set()

    def named(self, resource: str, identifier: object) -> bool:
        """Whether an entity got its ID here, rather than from whoever registered it."""
        return f"{resource}/{identifier}" in self._named

    def steps(self, graph: EpistemicGraphPort, mutation: Mutation) -> list[Step]:
        """Work out what was asked for, which can take several steps.

        Recording a run takes one for the analysis and one for each
        observation, so that no run can be logged while its outcome is left out.

        Raises:
            Rejected: If the graph or the rules refuse any of them.
        """
        if mutation.verb == "review" and not mutation.resource:
            mutation = replace(mutation, resource=reviewable(graph, mutation.identifier))
        known = _TAKES.get(mutation.verb)
        unknown = sorted(set(mutation.payload) - known) if known is not None else []
        if unknown:
            raise Rejected(
                f"{mutation.verb} takes {', '.join(sorted(known)) or 'nothing but an ID'}, "
                f"not {', '.join(unknown)}"
            )
        if mutation.verb == "record_result" and self._agent_rules:
            raise Rejected(RESULT_ALONE)
        note = None
        if self._files is not None and mutation.verb in ("record_run", "record_result"):
            mutation, note = versioned(graph, mutation, self._files)
        made: list[Step] = []
        for each in _run(mutation) if mutation.verb == "record_run" else [mutation]:
            made.append(self.step(graph, each))
            graph = made[-1].graph
        if note is not None:
            made[0] = replace(made[0], note=note)
        return made

    def step(self, graph: EpistemicGraphPort, mutation: Mutation) -> Step:
        """Work out the effect of one mutation on a graph.

        Raises:
            Rejected: If the mutation is malformed or the graph refuses it.
        """
        handlers = {
            "register": self._step_register,
            "set": self._step_set,
            "transition": self._step_transition,
            "remove": self._step_remove,
            "record_result": self._step_record_result,
            "review": self._step_review,
        }
        handler = handlers.get(mutation.verb)
        if handler is None:
            raise Rejected(f"Unknown verb: {mutation.verb!r} (use one of {', '.join(handlers)})")
        try:
            spec = spec_of(mutation.resource)
            if mutation.verb in ("register", "set") and isinstance(mutation.payload, Mapping):
                lone = wrap_lone_items(get_entity_class(mutation.resource), mutation.payload)
                mutation = replace(mutation, payload=lone)
            step = handler(graph, mutation, spec)
        except KeyError as exc:
            raise Rejected(str(exc.args[0])) from exc
        except EpistemicError as exc:
            raise Rejected(str(exc)) from exc
        if self._agent_rules:
            refusal = objection(graph, step.graph, mutation, step.identifier, self._agent_id)
            if refusal:
                raise Rejected(refusal)
        return step

    def _step_register(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> Step:
        resource = mutation.resource
        if resource == "review":
            raise Rejected("Use `review` to give one: it says what it is of, and who gave it")
        if mutation.payload.get("id") is None:
            named = new_id(
                spec.id_prefix, _telling(resource, spec, mutation.payload),
                getattr(graph, spec.collection_attr).__contains__,
            )
            mutation = replace(mutation, payload={**mutation.payload, "id": named})
            self._named.add(f"{resource}/{named}")
        today = {
            f.name: date.today().isoformat() for f in fields(get_entity_class(resource))
            if f.metadata.get("defaults_to") == "today" and mutation.payload.get(f.name) is None
        }
        if today:
            mutation = replace(mutation, payload={**mutation.payload, **today})
        note = None
        if resource == "prediction":
            read, note = _read_prediction(mutation.payload, {})
            mutation = replace(mutation, payload=read)
        self._require_valid_payload(resource, mutation.payload)
        entity = self._build(resource, mutation.payload)
        self._stamp_author(entity, spec, mutation.payload, registering=True)
        if getattr(entity, "created", _NO_FIELD) is None:
            entity.created = date.today()
        graph.expect((kind, other) for _, kind, other in outgoing(resource, entity))
        registered = getattr(graph, spec.register_method)(entity)
        return self._made_step(
            graph, mutation, _without_acceptances(registered, resource, entity.id),
            operation=f"register_{resource}",
            identifier=entity.id,
            message=f"Registered {resource} {entity.id!r}",
            note=note,
        )

    def _step_set(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> Step:
        resource, identifier = mutation.resource, mutation.identifier
        entity = require_entity(graph, resource, identifier)
        changes = normalize_payload(mutation.payload)
        if changes.get("id", identifier) != identifier:
            raise Rejected(
                f"Cannot change the id of {resource} {identifier!r}: "
                f"other entities refer to it. Register a new one instead"
            )
        current = entity_to_dict(entity)
        notes: list[str | None] = []
        if resource == "prediction":
            changes, read = _read_prediction(changes, current)
            notes.append(read)
            mutation = replace(mutation, payload=changes)
        self._require_valid_payload(resource, changes, partial=True)

        for field_name, date_field in spec.change_stamps.items():
            if (
                date_field not in changes
                and field_name in changes
                and changes[field_name] != current[field_name]
            ):
                changes[date_field] = date.today().isoformat()
        updated = self._build(resource, {**current, **changes})
        if resource == "prediction" and "adjudication_rationale" in changes:
            found = _observed_in(graph, updated)
            if found:
                changes.update(found)
                mutation = replace(mutation, payload=changes)
                updated = self._build(resource, {**current, **changes})
                taken = describe_predicted(updated.observed, updated.observed_uncertainty)
                notes.append(f"took observed {taken} from the evidence")
        self._stamp_author(updated, spec, changes, registering=False)
        if resource == "review" and changes.get("reply") != current["reply"] and "reply" in changes:
            updated.replied_by = self._agent_id if changes["reply"] else None
        after = getattr(graph, spec.update_method)(updated)
        if resource == "prediction" and entity.status != updated.status:
            notes.extend(_after_deciding(after, updated))
        return self._made_step(
            graph, mutation, after,
            operation=f"update_{resource}",
            identifier=identifier,
            message=f"Updated {resource} {identifier!r}",
            before={name: current[name] for name in changes},
            note="; ".join(filter(None, notes)) or None,
        )

    def _step_transition(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> Step:
        resource, identifier = mutation.resource, mutation.identifier
        if spec.transition_method is None:
            raise Rejected(f"{resource!r} does not support status transitions")
        entity = require_entity(graph, resource, identifier)
        new_status = mutation.payload.get("status")
        status_type = status_enum_type(resource)
        try:
            target = status_type(serialize_value(new_status))
        except ValueError:
            allowed = ", ".join(repr(member.value) for member in status_type)
            raise Rejected(
                f"Invalid status {new_status!r} for {resource} (use one of {allowed})"
            ) from None
        if entity.status == target:
            return self._made_step(
                graph, mutation, graph,
                operation=f"transition_{resource}",
                identifier=identifier,
                message=f"{resource.capitalize()} {identifier!r} is {target.value!r} already",
            )
        return self._made_step(
            graph, mutation, getattr(graph, spec.transition_method)(entity.id, target),
            operation=f"transition_{resource}",
            identifier=identifier,
            message=f"Transitioned {resource} {identifier!r} to {target.value!r}",
            before={"status": entity.status.value},
        )

    def _step_remove(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> Step:
        resource, identifier = mutation.resource, mutation.identifier
        entity = require_entity(graph, resource, identifier)
        removed = entity_to_dict(entity)
        return Step(
            mutation=mutation,
            before=removed,
            previous=graph,
            graph=_without_acceptances(
                getattr(graph, spec.remove_method)(entity.id), resource, entity.id
            ),
            operation=f"remove_{resource}",
            identifier=identifier,
            entity=removed,
            message=f"Removed {resource} {identifier!r}",
        )

    def _step_record_result(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> Step:
        resource, identifier = mutation.resource, mutation.identifier
        if resource != "analysis":
            raise Rejected(f"Results are recorded on an analysis, not on {resource!r}")
        entity = require_entity(graph, resource, identifier)
        if mutation.payload.get("result") is None:
            raise Rejected("A result is required")
        changes = {
            "last_result": mutation.payload["result"],
            "last_result_sha": mutation.payload.get("git_sha"),
            "last_result_date": mutation.payload.get("result_date"),
        }
        self._require_valid_payload(resource, changes, partial=True)
        current = entity_to_dict(entity)
        parsed = self._build(resource, {**current, **changes})
        return self._made_step(
            graph, mutation,
            graph.record_analysis_result(
                entity.id,
                parsed.last_result,
                git_sha=parsed.last_result_sha,
                result_date=parsed.last_result_date,
                parameters=mutation.payload.get("parameters"),
            ),
            operation="record_analysis_result",
            identifier=identifier,
            message=f"Recorded result of analysis {identifier!r}",
            before={name: current[name] for name in changes},
        )

    def _step_review(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> Step:
        resource, identifier = mutation.resource, mutation.identifier
        if resource not in TARGETS:
            raise Rejected(
                f"Only the verdict on a prediction, a hypothesis, an assumption or a discovery "
                f"can be reviewed, not {resource!r}"
            )
        entity = require_entity(graph, resource, identifier)
        agrees = mutation.payload.get("agrees")
        if not isinstance(agrees, bool):
            raise Rejected("Say whether you agree: 'agrees' is true or false")
        if not self._agent_id:
            raise Rejected("A review needs the name of whoever gives it (--by NAME, or agent_id)")
        note = str(mutation.payload.get("note") or "").strip() or None
        if note is None and self._agent_rules:
            raise Rejected(f"Say why you {'agree' if agrees else 'disagree'}: give a note")

        # Someone's review of what they reviewed before takes the place of the earlier one.
        mine = next((
            review for review in reviews_of(graph, resource, identifier)
            if review.id and review.by == self._agent_id
            and (resource != "prediction" or review.verdict_status == entity.status.value)
        ), None)
        rid = mine.id if mine else mutation.payload.get("id")
        if rid is None:
            rid = f"{RESOURCE_SPECS['review'].id_prefix}-{identifier}"
            if rid in graph.reviews:
                rid = new_id(rid, "", graph.reviews.__contains__)
            self._named.add(f"review/{rid}")
        review = Review(
            id=rid, agrees=agrees, note=note, found=mutation.payload.get("found"),
            by=self._agent_id, date=date.today(),
            reply=mine and mine.reply, replied_by=mine and mine.replied_by,
            **{resource: entity.id},
        )
        reviewed = (graph.remove_review(rid) if mine else graph).register_review(review)
        if resource == "prediction" and self._agent_id in parties(graph, entity):
            raise Rejected(
                f"{self._agent_id!r} decided {identifier} or recorded evidence it rests on: "
                f"a review has to come from someone else"
            )
        what = (
            f"the verdict on {identifier!r} ({entity.status.value})" if resource == "prediction"
            else repr(identifier)
        )
        current = entity_to_dict(entity)
        return Step(
            mutation=replace(mutation, payload={**mutation.payload, "id": rid}),
            before={name: current[name] for name in _REVIEWED[resource]},
            previous=graph,
            graph=reviewed,
            operation=f"review_{resource}",
            identifier=identifier,
            entity=entity_to_dict(reviewed.reviews[rid]),
            message=f"{'Agreed with' if agrees else 'Objected to'} {what}",
        )

    def _made_step(
        self,
        previous: EpistemicGraphPort,
        mutation: Mutation,
        graph: EpistemicGraphPort,
        *,
        operation: str,
        identifier: str,
        message: str,
        before: Mapping[str, object] | None = None,
        note: str | None = None,
    ) -> Step:
        """Assemble a step whose entity is still in the graph afterwards."""
        entity = entity_to_dict(require_entity(graph, mutation.resource, identifier))
        if mutation.resource == "prediction" and mutation.payload.get("supersedes"):
            note = "; ".join(filter(None, (note, _replaced(previous, graph, entity["supersedes"]))))
        before = before or {}
        status = entity.get("status")
        invalidating = RESOURCE_SPECS[mutation.resource].invalidating_statuses
        return Step(
            mutation=_settled(mutation, entity),
            before=before,
            previous=previous,
            graph=graph,
            operation=operation,
            identifier=identifier,
            entity=entity,
            message=message,
            invalidates=status in invalidating and before.get("status", status) != status,
            note=note,
        )

    def _build(self, resource: str, payload: Mapping[str, object]) -> object:
        """Construct the typed entity, or reject the payload."""
        try:
            return build_entity(resource, payload)
        except (TypeError, ValueError) as exc:
            raise Rejected(f"Invalid payload: {exc}") from exc

    def _require_valid_payload(
        self, resource: str, payload: Mapping[str, object], *, partial: bool = False
    ) -> None:
        """Reject the payload if schema validation finds anything CRITICAL."""
        if self._payload_validator is None:
            return
        only_changes = {"partial": True} if partial else {}
        findings = self._payload_validator.validate(resource, payload, **only_changes)
        critical = [f for f in findings if f.severity == Severity.CRITICAL]
        if critical:
            details = "; ".join(f.message for f in critical)
            raise Rejected(f"Payload validation failed: {details}", findings)

    def _stamp_author(
        self,
        entity: object,
        spec: ResourceSpec,
        payload: Mapping[str, object],
        *,
        registering: bool,
    ) -> None:
        """Record the session's agent as author, unless one was given.

        An update stamps only what it writes: editing an entity does not
        make someone the author of a part they did not touch.
        """
        if self._agent_id is None or not spec.author_path:
            return
        if not registering and spec.author_path[0] not in payload:
            return
        *parents, leaf = spec.author_path
        target = entity
        for name in parents:
            target = getattr(target, name)
            if target is None:
                return
        if getattr(target, leaf) is None:
            setattr(target, leaf, self._agent_id)


def reviewable(graph: EpistemicGraphPort, identifier: str) -> str:
    """Return which kind of thing that can be reviewed an ID is of.

    ``"prediction"`` if there is no such thing.
    """
    return next((
        kind for kind in TARGETS
        if identifier in getattr(graph, RESOURCE_SPECS[kind].collection_attr)
    ), "prediction")


def result_mutation(
    identifier: str, result: object, git_sha: str | None, result_date: date | str | None
) -> Mutation:
    """Describe an analysis result, dating it today unless told otherwise."""
    return Mutation("record_result", "analysis", identifier, {
        "result": result, "git_sha": git_sha, "result_date": result_date or date.today(),
    })


def _run(mutation: Mutation) -> list[Mutation]:
    """Take a run apart: the result of the analysis, and each observation it yielded.

    Raises:
        Rejected: If it does not say what was observed.
    """
    fields = dict(mutation.payload)
    result, git_sha = fields.pop("result", None), fields.pop("git_sha", None)
    recorded = result_mutation(
        mutation.identifier, result, git_sha, fields.pop("result_date", None)
    )
    several = fields.pop("observations", None)
    fields |= fields.pop("observation", None) or {}
    if "observation_id" in fields:
        fields["id"] = fields.pop("observation_id")
    if several and fields:
        raise Rejected("Give observations, or description and predictions for one, not both")
    observations = [fields] if several is None and fields else list(several or [])
    if not observations:
        raise Rejected(
            "A run yields at least one observation, of what came out of it: give a "
            "description, or observations"
        )
    if len(observations) > 1 and any("value" not in item for item in observations):
        raise Rejected(
            "Give each observation its own value: with several, the result cannot stand "
            "for all of them"
        )
    source = f"analysis:{mutation.identifier}" + (f"@{git_sha}" if git_sha else "")
    defaults = {"value": result, "date": recorded.payload["result_date"], "source": source}
    return [recorded, *(
        Mutation("register", "observation", payload={**defaults, **item}) for item in observations
    )]


def _telling(resource: str, spec: ResourceSpec, payload: Mapping[str, object]) -> str:
    """Return what a new entity is to be named after."""
    if resource == "analysis":
        path = str(payload.get("path") or "").replace("\\", "/")
        return PurePosixPath(path).stem or str(payload.get("command") or "")
    if resource == "acceptance":
        return str(payload.get("source") or "").partition("/")[2]
    return str(payload.get(spec.brief[0]) or "")


def _read_prediction(
    payload: Mapping[str, object], current: Mapping[str, object]
) -> tuple[dict[str, object], str | None]:
    """Put what a prediction claims into the form in which it is stored.

    Text such as ``"< 0.03"`` becomes a range, and ``"0.15 ± 0.01"`` a number
    with its uncertainty (see ``criteria.read_predicted``).

    Returns:
        tuple: The payload as it is to be applied, and a note on how the
            claim was read, if there is anything to say.

    Raises:
        Rejected: If the claim is malformed, such as an empty range.
    """
    if "predicted" not in payload and "predicted_uncertainty" not in payload:
        return dict(payload), None
    value = payload["predicted"] if "predicted" in payload else current.get("predicted")
    uncertainty = (
        payload["predicted_uncertainty"] if "predicted_uncertainty" in payload
        else current.get("predicted_uncertainty")
    )
    try:
        reading = read_predicted(value, uncertainty)
    except ValueError as exc:
        raise Rejected(str(exc)) from exc
    read = dict(payload)
    if "predicted" in payload or reading.predicted != value:
        read["predicted"] = reading.predicted
    if "predicted_uncertainty" in payload or reading.uncertainty != uncertainty:
        read["predicted_uncertainty"] = reading.uncertainty
    return read, reading.note if "predicted" in payload else None


def _observed_in(graph: EpistemicGraphPort, prediction: Prediction) -> dict[str, object]:
    """Return what a verdict leaves out that the evidence it cites says."""
    if (
        prediction.status not in ADJUDICATED
        or prediction.measurement_regime != MeasurementRegime.MEASURED
    ):
        return {}
    return {
        name: serialize_value(value) for name, value in observed_in(graph, prediction).items()
    }


def _after_deciding(graph: EpistemicGraphPort, prediction: Prediction) -> list[str]:
    """Say what a verdict asks for.

    That is a review by someone else and, if it is a refutation, a look at
    what its hypotheses said would refute them.
    """
    asked = []
    if prediction.status == PredictionStatus.REFUTED and prediction.hypothesis_ids:
        found = (graph.hypotheses.get(hid) for hid in sorted(prediction.hypothesis_ids))
        asked += [
            f"{hypothesis.id} said this would refute it: {hypothesis.refutation_criteria!r}"
            for hypothesis in found if hypothesis is not None and hypothesis.refutation_criteria
        ]
        rationale = prediction.adjudication_rationale
        if not (rationale and rationale.fault):
            asked.append(
                "if what failed is not the hypothesis but the derivation or the test, say so with "
                "`fault` in the adjudication_rationale"
            )
    if awaiting_review(graph, prediction) is not None:
        asked.append("it awaits review by someone else")
    return asked


def _without_acceptances(
    graph: EpistemicGraphPort, resource: str, identifier: str
) -> EpistemicGraphPort:
    """Drop what was accepted about an entity that is gone.

    Otherwise it would also count for the next entity to get that ID.
    """
    for owner, owner_id, _ in sorted(graph.referrers(resource, identifier)):
        if owner == "acceptance":
            graph = graph.remove_acceptance(owner_id)
    return graph


def _settled(mutation: Mutation, entity: Mapping[str, object]) -> Mutation:
    """Fix what a mutation rests on to what that was when it was made.

    Replayed on a newer graph, a result would otherwise be taken to be
    computed with parameter values that came later, and a decision to be based
    on evidence as it was edited since.
    """
    payload = dict(mutation.payload)
    if mutation.verb == "record_result":
        payload["parameters"] = entity["last_result_parameters"]
    elif payload.get("adjudication_rationale") is not None:
        payload["adjudication_rationale"] = {
            "text": entity["adjudication_rationale"]["text"],
            **(payload["adjudication_rationale"]
               if isinstance(payload["adjudication_rationale"], Mapping) else {}),
            "evidence_refs": entity["adjudication_rationale"]["evidence_refs"],
        }
    else:
        return mutation
    return replace(mutation, payload=payload)


def _replaced(before: EpistemicGraphPort, after: EpistemicGraphPort, pid: str) -> str:
    """Say what became of a prediction that another one supersedes."""
    was, now = (graph.predictions[pid].status.value for graph in (before, after))
    if was == now:
        return f"{pid} stays {now}: that verdict is final"
    return f"{pid} was {was} and is {now} now"


__all__ = ["Step", "Stepper", "result_mutation", "reviewable"]
