"""The single mutation/query boundary for the control plane.

Consumer adapters route all operations through the Gateway.

Responsibilities:
  - Hold an EpistemicGraphPort instance for the lifetime of a session.
    This may be in-memory (EpistemicGraph) or DB-backed (lazy-loading proxy).
  - Resource-oriented register/get/list/set/transition/remove/query operations.
  - Payload parsing and normalization.
  - Resource key validation.
  - Dry-run semantics (validate without mutating).
  - Post-mutation invariant enforcement (new CRITICAL findings block mutation).
  - All-or-nothing batches, and replaying unsaved changes onto a newer graph.

Not responsible for:
  - Persistence. That belongs to EpistemeClient via GraphRepository.
  - Prose sync, view rendering, or any I/O of its own.
  - Formatting human CLI output.

Every change, single or batched, takes the same route: ``_step`` works out the
new graph for one mutation, and ``_check`` decides whether the outcome may be
committed.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields, replace
from datetime import date
import json
from pathlib import PurePosixPath

from ._gateway_catalog import QUERY_SPECS, RESOURCE_SPECS, ResourceSpec
from ._gateway_results import GatewayResult, Mutation
from .agent_rules import RESULT_ALONE, objection
from .schema import describe_queries, describe_resource, describe_resources
from .search import search
from .validate import validate_project
from ..epistemic.criteria import describe_predicted, observed_in, read_predicted
from ..epistemic.codec import (
    build_entity,
    content_hash,
    entity_id_type,
    entity_to_dict,
    get_entity_class,
    normalize_payload,
    reference_fields,
    serialize_value,
    status_enum_type,
    wrap_lone_items,
)
from ..epistemic.evidence import ADJUDICATED
from ..epistemic.history import Changes, changes_between, visible_changes
from ..epistemic.links import forward_fields, outgoing
from ..epistemic.model import Prediction, Review
from ..epistemic.naming import new_id
from ..epistemic.ports import (
    EpistemicGraphPort,
    PayloadValidator,
    GraphValidator,
    TransactionLog,
)
from ..epistemic.reviews import TARGETS, parties, reviews_of
from ..epistemic.types import Finding, MeasurementRegime, Severity
from ..epistemic.errors import EpistemicError


_NO_FIELD = object()

_REVIEWED = {
    "prediction": (
        "status", "observed", "observed_uncertainty", "observed_bound", "adjudication_rationale",
        "predicted", "predicted_uncertainty",
    ),
    "hypothesis": ("status", "statement"),
    "assumption": ("status", "statement"),
}
"""What a review is of. If another session changed any of it, the review is a conflict."""


class _Rejected(Exception):
    """A mutation was refused before reaching the invariant check."""

    def __init__(self, message: str, findings: list[Finding] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.findings = findings or []


@dataclass(frozen=True)
class _Step:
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


@dataclass(frozen=True)
class _Unsaved:
    """What has to be remembered about a committed step in order to replay it."""

    mutation: Mutation
    before: Mapping[str, object]
    identifier: str
    transaction_id: str | None
    changes: Changes

    @classmethod
    def of(cls, step: _Step, transaction_id: str | None, changes: Changes) -> _Unsaved:
        return cls(step.mutation, step.before, step.identifier, transaction_id, changes)


class Gateway:
    """Single mutation/query boundary for the control plane.

    Holds a reference to an ``EpistemicGraphPort`` instance for the session
    lifetime. This may be a concrete ``EpistemicGraph`` (in-memory) or a
    DB-backed proxy implementing the same protocol. Either way, the Gateway
    treats it identically via the protocol.

    Every operation returns a ``GatewayResult`` and never raises for bad
    input. Persistence is the caller's responsibility
    (``EpistemeClient.save()``).
    """

    def __init__(
        self,
        graph: EpistemicGraphPort,
        validator: GraphValidator,
        payload_validator: PayloadValidator | None = None,
        transaction_log: TransactionLog | None = None,
        agent_id: str | None = None,
        agent_rules: bool = False,
    ) -> None:
        """Initialize a gateway with an epistemic graph instance.

        Args:
            graph: Any ``EpistemicGraphPort`` implementation. Typically a concrete
                ``EpistemicGraph()`` for in-memory sessions or a pre-loaded graph
                from a ``GraphRepository`` (JSON, DB-backed, etc.) for persistent
                sessions. The Gateway treats all implementations identically.
            validator: Domain validation service (invariant checks).
            payload_validator: Optional schema validator for incoming
                payloads. If ``None``, schema validation is skipped.
            transaction_log: Optional log that each committed mutation is
                recorded in.
            agent_id: Identity of the person or agent using this session.
                Recorded in the transaction log and, where an entity has a
                place for its author, on the entity.
            agent_rules: Refuse changes that would mean taking an agent's
                account of its own work on trust (see ``agent_rules.py``).
        """
        self._graph = graph
        self._validator = validator
        self._payload_validator = payload_validator
        self._transaction_log = transaction_log
        self._agent_id = agent_id
        self._agent_rules = agent_rules
        self._unsaved: list[_Unsaved] = []
        self._named: set[str] = set()       # refs of what got its ID here

    @property
    def graph(self) -> EpistemicGraphPort:
        """The current in-memory epistemic graph."""
        return self._graph

    @property
    def unsaved(self) -> list[Mutation]:
        """Mutations committed since the graph was last loaded or saved."""
        return [entry.mutation for entry in self._unsaved]

    @property
    def unsaved_changes(self) -> dict[str, Changes]:
        """What each unsaved mutation changed, by its transaction ID."""
        return {
            entry.transaction_id: entry.changes for entry in self._unsaved if entry.transaction_id
        }

    def validate(self) -> list[Finding]:
        """Run domain validation against the current in-memory graph.

        Returns:
            list[Finding]: All findings from the domain validator.
        """
        return self._validator.validate(self._graph)

    def resolve_resource(self, resource: str) -> str:
        """Validate and return a canonical resource key.

        Args:
            resource: Canonical resource key such as ``"hypothesis"`` or
                ``"dead_end"``.

        Returns:
            str: The same canonical resource key.

        Raises:
            KeyError: If the resource is not supported.
        """
        if resource not in RESOURCE_SPECS:
            raise KeyError(
                f"Unknown resource: {resource!r} (use one of {', '.join(RESOURCE_SPECS)})"
            )
        return resource

    # ── Mutations ─────────────────────────────────────────────────

    def register(
        self,
        resource: str,
        payload: Mapping[str, object],
        *,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Register a new resource entity.

        Validates payload, builds entity, registers on the in-memory graph,
        enforces domain invariants. Updates the held graph on success.

        Args:
            resource: Canonical resource key.
            payload: Entity attributes as a primitive mapping. Without an
                ``id``, one is made from what it says (see ``naming.py``).
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``"ok"`` on success, ``"BLOCKED"`` on invariant
                failure, ``"error"`` on bad input.
        """
        return self._apply_one(Mutation("register", resource, payload=payload), dry_run)

    def set(
        self,
        resource: str,
        identifier: str,
        payload: Mapping[str, object],
        *,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Update fields on an existing resource entity.

        Fields absent from ``payload`` are left alone. ``None`` resets a
        field to its default. Changing ``status`` is held to the same
        lifecycle rules as ``transition``, which makes it possible to
        adjudicate a prediction and record why in one step.

        Args:
            resource: Canonical resource key.
            identifier: String form of the entity's ID.
            payload: Partial entity attributes to apply.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``"ok"`` on success, ``"BLOCKED"`` on invariant
                failure, ``"error"`` on bad input.
        """
        return self._apply_one(Mutation("set", resource, identifier, payload), dry_run)

    def transition(
        self,
        resource: str,
        identifier: str,
        new_status: str,
        *,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Transition a resource entity to a new status.

        Args:
            resource: Canonical resource key.
            identifier: String form of the entity's ID.
            new_status: Target status value (matched against the
                resource's status enum).
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``"ok"`` on success, ``"error"`` if the
                resource does not support transitions.
        """
        payload = {"status": new_status}
        return self._apply_one(Mutation("transition", resource, identifier, payload), dry_run)

    def remove(
        self,
        resource: str,
        identifier: str,
        *,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Remove an entity, for correcting mistakes in the record.

        Refused while anything structurally depends on the entity. To record
        that something turned out to be wrong, use ``transition`` instead:
        that keeps the history.

        Args:
            resource: Canonical resource key.
            identifier: String form of the entity's ID.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``data["resource"]`` is the entity as it was.
        """
        return self._apply_one(Mutation("remove", resource, identifier), dry_run)

    def record_analysis_result(
        self,
        identifier: str,
        result: object,
        *,
        git_sha: str | None = None,
        result_date: date | str | None = None,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Record the output of an analysis the caller has run.

        Also records the parameter values in force, which later staleness
        checks compare against.

        Args:
            identifier: ID of the registered analysis.
            result: The output value.
            git_sha: Git SHA of the analysis code that produced it.
            result_date: When it was produced. Defaults to today.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``data["resource"]`` is the updated analysis.
        """
        if self._agent_rules:
            return self._error_result(RESULT_ALONE)
        return self._apply_one(
            self._result_mutation(identifier, result, git_sha, result_date), dry_run
        )

    def record_run(
        self,
        analysis_id: str,
        result: object,
        observation: Mapping[str, object] | Iterable[Mapping[str, object]],
        *,
        git_sha: str | None = None,
        result_date: date | str | None = None,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Record an analysis result together with the observations it yields.

        All are recorded or none is, so a run cannot be logged while its
        outcome is quietly left out.

        Args:
            analysis_id: ID of the registered analysis that was run.
            result: The output value.
            observation: Fields of the observation to register, or a list of
                them when the run measured several things, each bearing on
                its own predictions. ``description`` is required. ``value``
                defaults to ``result`` when there is one observation,
                ``date`` to the result date, ``source`` to a reference to the
                analysis, and ``id`` to one made from the description.
            git_sha: Git SHA of the analysis code that produced it.
            result_date: When it was produced. Defaults to today.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: As for ``apply``, with the analysis then the
                observations in ``data["items"]``.
        """
        observations = [observation] if isinstance(observation, Mapping) else list(observation)
        if not observations:
            return self._error_result("A run yields at least one observation: what came out of it")
        if len(observations) > 1 and any("value" not in item for item in observations):
            return self._error_result(
                "Give each observation its own value: with several, the result cannot stand "
                "for all of them"
            )
        recorded = self._result_mutation(analysis_id, result, git_sha, result_date)
        source = f"analysis:{analysis_id}" + (f"@{git_sha}" if git_sha else "")
        defaults = {"value": result, "date": recorded.payload["result_date"], "source": source}
        return self._apply_all(
            [recorded, *(
                Mutation("register", "observation", payload={**defaults, **item})
                for item in observations
            )],
            dry_run,
        )

    def apply(
        self,
        mutations: Iterable[Mutation | Mapping[str, object]],
        *,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Apply several mutations as one: all of them, or none.

        Later mutations see the effect of earlier ones, and invariants are
        checked once on the outcome. That makes it possible to register
        entities that are only valid together.

        Args:
            mutations: The mutations in order, as ``Mutation`` objects or
                equivalent mappings.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``data["items"]`` has one entry per mutation.
        """
        parsed: list[Mutation] = []
        for number, item in enumerate(mutations, start=1):
            try:
                parsed.append(item if isinstance(item, Mutation) else Mutation(**item))
            except TypeError as exc:
                return self._error_result(f"Mutation {number} is malformed: {exc}")
        if self._agent_rules and any(m.verb == "record_result" for m in parsed):
            return self._error_result(RESULT_ALONE)
        return self._apply_all(parsed, dry_run)

    def review(
        self,
        identifier: str,
        agrees: bool,
        note: str | None = None,
        *,
        resource: str | None = None,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Record what someone makes of a verdict, a hypothesis or an assumption.

        A review of a verdict has to come from someone other than whoever
        decided it or recorded the evidence it cites, and no longer counts
        when the verdict changes. A hypothesis or an assumption can only be
        objected to. Each review is kept. Giving another one of the same
        verdict replaces one's own.

        Args:
            identifier: ID of a decided prediction, a hypothesis or an
                assumption.
            agrees: Whether the reviewer agrees.
            note: Why. Required to disagree, and for agents also to agree.
            resource: Which kind of thing the ID is of. Only needed if there
                are two things by that name, and it is not the prediction.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``data["resource"]`` is the review.
                ``status="error"`` without a name for the reviewer, or from
                someone who took part in the verdict.
        """
        return self._apply_one(
            Mutation("review", resource or self.reviewable(identifier), identifier,
                     {"agrees": agrees, "note": note}),
            dry_run,
        )

    def reviewable(self, identifier: str) -> str:
        """Return which kind of thing that can be reviewed an ID is of.

        Args:
            identifier: ID of a prediction, a hypothesis or an assumption.

        Returns:
            str: Its resource key. ``"prediction"`` if there is no such thing.
        """
        return next((
            kind for kind in TARGETS
            if identifier in getattr(self._graph, RESOURCE_SPECS[kind].collection_attr)
        ), "prediction")

    def accept(self, code: str, reason: str, *, dry_run: bool = False) -> GatewayResult:
        """Accept an open finding as it is, so that it no longer counts as open.

        Args:
            code: The finding's ``code``.
            reason: Why it is all right as it is.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``data["resource"]`` is the acceptance.
                ``status="error"`` if there is no such finding, it is accepted
                already, or it is CRITICAL.
        """
        findings = validate_project(self._graph, thorough=False)
        found = next((f for f in findings if f.code == code), None)
        if found is None:
            return self._error_result(f"There is no finding {code!r} that can be accepted")
        if found.severity == Severity.CRITICAL:
            return self._error_result(
                f"Finding {code!r} is CRITICAL: it has to be resolved, not accepted"
            )
        if found.accepted is not None:
            return self._error_result(f"Finding {code!r} is accepted already: {found.accepted}")
        return self.register("acceptance", {
            "source": found.source, "finding": found.message, "reason": reason,
        }, dry_run=dry_run)

    # ── Reads ─────────────────────────────────────────────────────

    def get(self, resource: str, identifier: str) -> GatewayResult:
        """Retrieve a single resource entity by ID.

        Args:
            resource: Canonical resource key.
            identifier: String form of the entity's ID.

        Returns:
            GatewayResult: ``data["resource"]`` is the serialized entity
                on success, or ``status="error"`` if not found.
        """
        try:
            entity = self._require_entity(self._graph, resource, identifier)
        except _Rejected as exc:
            return self._error_result(exc.message)
        return GatewayResult(
            status="ok",
            changed=False,
            message=f"Found {resource} {identifier!r}",
            data={"resource": entity_to_dict(entity)},
        )

    def list(self, resource: str, **filters: object) -> GatewayResult:
        """List all entities of a resource type, optionally filtered.

        Entities are sorted by ID for deterministic output. Filters use
        list-contains, dict-subset, or scalar-equality semantics.

        Args:
            resource: Canonical resource key.
            **filters: Field-value pairs to match.

        Returns:
            GatewayResult: ``data["items"]`` is the matching entity list;
                ``data["count"]`` is the total. ``status="error"`` if a
                filter names a field the resource does not have.
        """
        return self.page(resource, filters)

    def page(
        self, resource: str, filters: Mapping[str, object] | None = None, *,
        limit: int | None = None, offset: int = 0,
    ) -> GatewayResult:
        """List some of the entities of a resource type, as ``list`` does.

        Args:
            resource: Canonical resource key.
            filters: Field-value pairs to match.
            limit: At most this many.
            offset: How many to skip.

        Returns:
            GatewayResult: As ``list`` does. If there are many more than asked
                for, not all are counted: ``data["more"]`` then says that
                there are more than ``data["count"]``.
        """
        try:
            self.resolve_resource(resource)
        except KeyError as exc:
            return self._error_result(exc.args[0])

        filters = filters or {}
        known = get_entity_class(resource).__dataclass_fields__
        unknown = sorted(set(filters) - set(known))
        if unknown:
            return self._error_result(
                f"Cannot filter {resource} by {unknown}: no such field (it has {', '.join(known)})"
            )
        wanted = normalize_payload(filters)
        collection = getattr(self._graph, RESOURCE_SPECS[resource].collection_attr)
        candidates = (
            entity_to_dict(collection[identifier])
            for identifier in self._candidates(resource, wanted)
        )
        return _some(
            (item for item in candidates if self._matches_filters(item, wanted)),
            f"Listed {{}} {resource}(s)", limit, offset,
            total=None if wanted else len(collection),
        )

    def search(
        self, text: str, resource: str | None = None, *, limit: int | None = None
    ) -> GatewayResult:
        """Find entities by the words in them.

        Args:
            text: Words that all have to occur, in any order.
            resource: Only this kind of entity.
            limit: At most this many.

        Returns:
            GatewayResult: ``data["items"]`` has the ``resource``, ``id`` and
                ``status`` of each match, and the ``field`` and ``text`` where
                it was found. ``data["count"]`` is how many there are, or
                fewer if ``data["more"]`` says so (see ``page``).
        """
        if resource is not None and resource not in RESOURCE_SPECS:
            return self._error_result(f"Unknown resource: {resource!r}")
        if not text.strip():
            return self._error_result("Say what to look for")
        return _some(search(self._graph, text, resource), "Found {} match(es)", limit)

    def query(self, query_type: str, **params: object) -> GatewayResult:
        """Run a named read-only query across the epistemic graph.

        Args:
            query_type: One of the keys in ``QUERY_SPECS``.
            **params: The ID it takes, named after its resource, such as
                ``hypothesis="H-001"``. The names that version 0.3 used
                (``cid``, ``pid``, ``aid``) still work.

        Returns:
            GatewayResult: ``data["result"]`` holds the serialized query
                result. ``status="error"`` if the query type or an ID is
                unknown, or the parameters do not match the query's.
        """
        spec = QUERY_SPECS.get(query_type)
        if spec is None:
            return self._error_result(
                f"Unknown query type: {query_type!r} (use one of {', '.join(QUERY_SPECS)})"
            )
        if set(params) not in ({spec.takes}, {_FORMERLY[spec.takes]}):
            return self._error_result(
                f"Query {query_type!r} takes {spec.takes}=<{spec.takes} ID>; got {sorted(params)}"
            )
        [identifier] = params.values()
        try:
            found = self._require_entity(self._graph, spec.takes, identifier)
        except _Rejected as exc:
            return self._error_result(exc.message)

        result = getattr(self._graph, spec.method_name)(found.id)
        return GatewayResult(
            status="ok",
            changed=False,
            message=f"Query {query_type!r} completed",
            data={"result": serialize_value(result)},
        )

    def describe(self, resource: str | None = None) -> GatewayResult:
        """Describe what can be recorded and asked, for discovery by agents.

        Args:
            resource: Canonical resource key, or ``None`` for an overview.

        Returns:
            GatewayResult: For a resource, its fields (type, allowed values,
                whether required) and status transitions. Otherwise the
                resources and the available queries, with what each is for.
        """
        if resource is None:
            data = {"resources": describe_resources(), "queries": describe_queries()}
            return GatewayResult("ok", False, "Described the catalog", data=data)
        try:
            self.resolve_resource(resource)
        except KeyError as exc:
            return self._error_result(exc.args[0])
        return GatewayResult(
            "ok", False, f"Described {resource}", data=describe_resource(resource)
        )

    def history(
        self,
        identifier: str | None = None,
        *,
        resource: str | None = None,
        agent_id: str | None = None,
        since: date | str | None = None,
        limit: int | None = None,
    ) -> GatewayResult:
        """Show what was changed, when, and by whom.

        Changes that were made before the log kept old and new values are
        listed without them.

        Args:
            identifier: Only changes that affected the entity with this ID.
            resource: Only changes to this kind of entity.
            agent_id: Only changes by this person or agent.
            since: Only changes from this date on.
            limit: At most this many, the latest ones.

        Returns:
            GatewayResult: ``data["items"]`` is the changes, latest first, and
                ``data["count"]`` how many there are (see ``page``).
                Each has ``when``, ``who``, ``operation``, ``resource``,
                ``id``, and ``changes``: old and new value by field. For an
                ``identifier``, they are those of that entity, also when the
                operation was on another one.
        """
        if self._transaction_log is None:
            return self._error_result("There is no log here: it is kept in a workspace")
        if resource is not None and resource not in RESOURCE_SPECS:
            return self._error_result(f"Unknown resource: {resource!r}")
        told = (
            item
            for entry in self._transaction_log.latest(identifier, agent_id)
            if (agent_id is None or entry.get("agent_id") == agent_id)
            and (since is None or str(entry["timestamp"])[:10] >= str(since)[:10])
            for item in reversed(_told(entry, resource, identifier))
        )
        found = _some(told, "Found {} change(s)", limit)
        if identifier is not None and not found.data["count"]:
            return self._error_result(f"No change to {identifier!r} is on record")
        return found

    # ── Working with stored graphs ────────────────────────────────

    def adopt(self, graph: EpistemicGraphPort) -> None:
        """Hold a graph that matches storage, having nothing left to save.

        Called by the persistence layer after a load or a successful save.
        Not a way to make changes.

        Args:
            graph: The graph as it is in storage.
        """
        self._graph = graph
        self._unsaved = []

    def rebase(self, graph: EpistemicGraphPort) -> GatewayResult:
        """Replay this session's unsaved mutations on top of a newer graph.

        Used when another session has saved in the meantime. Changes to
        different things combine. A change to something the other session
        also changed is a conflict, and so is a combination that breaks an
        invariant: then nothing happens here and the caller decides.

        Args:
            graph: The newer graph, as loaded from storage.

        Returns:
            GatewayResult: ``"ok"`` with the gateway now holding the combined
                graph, or ``"error"``/``"BLOCKED"`` with the gateway as it
                was. ``data["name_taken"]`` says that nothing is wrong but
                that someone else was given the same ID at the same time.
        """
        steps: list[_Step] = []
        current = graph
        for original in self._unsaved:
            mutation = original.mutation
            what = f"{mutation.verb} {mutation.resource} {original.identifier!r}"
            if mutation.verb == "restore":
                return self._error_result(f"Conflict: {what} would discard newer changes")
            try:
                step = self._step(current, mutation)
            except _Rejected as exc:
                refused = self._error_result(
                    f"Conflict: {what}: {exc.message}", findings=exc.findings
                )
                made = "review" if mutation.verb == "review" else mutation.resource
                name = mutation.payload.get("id")
                if (
                    mutation.verb in ("register", "review")
                    and f"{made}/{name}" in self._named
                    and name in getattr(graph, RESOURCE_SPECS[made].collection_attr)
                ):
                    refused.data = {"name_taken": name}
                return refused
            changed = sorted(
                name for name, value in original.before.items()
                if content_hash(step.before.get(name)) != content_hash(value)
            )
            if changed:
                return self._error_result(
                    f"Conflict: {what}: another session has changed {', '.join(changed)}"
                )
            steps.append(step)
            current = step.graph

        introduced, blocking = self._check(steps) if steps else ([], [])
        if blocking:
            return self._blocked_result(blocking, introduced)
        self._graph = current
        self._unsaved = [
            _Unsaved.of(step, original.transaction_id, changes_between(step.previous, step.graph))
            for step, original in zip(steps, self._unsaved)
        ]
        return GatewayResult("ok", bool(steps), f"Rebased {len(steps)} mutation(s)", introduced)

    def restore(self, graph: EpistemicGraphPort, label: str) -> GatewayResult:
        """Replace the whole graph with an earlier snapshot of it.

        The snapshot was a valid state of this graph, so it is taken as it
        is, open findings included.

        Args:
            graph: The snapshot's graph.
            label: The snapshot's label, for the transaction log.

        Returns:
            GatewayResult: ``"ok"``, with findings that the current graph
                does not have.
        """
        if self._agent_rules:
            return self._error_result(
                "Restoring a snapshot discards what was recorded since. Leave it to a person"
            )
        step = _Step(
            mutation=Mutation("restore", "graph", label, {"content": content_hash(graph)}),
            before={},
            previous=self._graph,
            graph=graph,
            operation="restore_snapshot",
            identifier=label,
            entity={},
            message=f"Restored snapshot {label!r}",
            invalidates=True,
        )
        return self._commit([step], False, message=step.message, data=None)

    # ── Private helpers ───────────────────────────────────────────

    def _apply_one(self, mutation: Mutation, dry_run: bool) -> GatewayResult:
        """Run a single mutation through the shared commit path."""
        try:
            step = self._step(self._graph, mutation)
        except _Rejected as exc:
            return self._error_result(exc.message, findings=exc.findings)
        message = step.message + (f"; {step.note}" if step.note else "")
        return self._commit([step], dry_run, message=message, data={"resource": step.entity})

    def _apply_all(self, mutations: list[Mutation], dry_run: bool) -> GatewayResult:
        """Run several mutations through the shared commit path, as one."""
        steps: list[_Step] = []
        graph = self._graph
        for number, mutation in enumerate(mutations, start=1):
            try:
                step = self._step(graph, mutation)
            except _Rejected as exc:
                name = mutation.identifier or mutation.payload.get("id", "")
                where = f"Mutation {number} ({mutation.verb} {mutation.resource} {name!r})"
                return self._error_result(f"{where}: {exc.message}", findings=exc.findings)
            steps.append(step)
            graph = step.graph
        if not steps:
            return self._error_result("No mutations to apply")

        items = [
            {
                "resource_type": "review" if step.mutation.verb == "review"
                else step.mutation.resource,
                "resource": step.entity,
            }
            for step in steps
        ]
        notes = [f"{step.identifier}: {step.note}" for step in steps if step.note]
        message = "; ".join([f"Applied {len(steps)} mutation(s)", *notes])
        return self._commit(steps, dry_run, message=message, data={"items": items})

    def _step(self, graph: EpistemicGraphPort, mutation: Mutation) -> _Step:
        """Work out the effect of one mutation on a graph.

        Raises:
            _Rejected: If the mutation is malformed or the graph refuses it.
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
            raise _Rejected(f"Unknown verb: {mutation.verb!r} (use one of {', '.join(handlers)})")
        try:
            self.resolve_resource(mutation.resource)
            if mutation.verb in ("register", "set") and isinstance(mutation.payload, Mapping):
                lone = wrap_lone_items(get_entity_class(mutation.resource), mutation.payload)
                mutation = replace(mutation, payload=lone)
            step = handler(graph, mutation, self._resource_spec(mutation.resource))
        except KeyError as exc:
            raise _Rejected(str(exc.args[0])) from exc
        except EpistemicError as exc:
            raise _Rejected(str(exc)) from exc
        if self._agent_rules:
            refusal = objection(graph, step.graph, mutation, step.identifier, self._agent_id)
            if refusal:
                raise _Rejected(refusal)
        return step

    def _step_register(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> _Step:
        resource = mutation.resource
        if resource == "review":
            raise _Rejected("Use `review` to give one: it says what it is of, and who gave it")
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
    ) -> _Step:
        resource, identifier = mutation.resource, mutation.identifier
        entity = self._require_entity(graph, resource, identifier)
        changes = normalize_payload(mutation.payload)
        if changes.get("id", identifier) != identifier:
            raise _Rejected(
                f"Cannot change the id of {resource} {identifier!r}: "
                f"other entities refer to it. Register a new one instead"
            )
        current = entity_to_dict(entity)
        note = None
        if resource == "prediction":
            changes, note = _read_prediction(changes, current)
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
                note = "; ".join(filter(None, (note, f"took observed {taken} from the evidence")))
        self._stamp_author(updated, spec, changes, registering=False)
        if resource == "review" and changes.get("reply") != current["reply"] and "reply" in changes:
            updated.replied_by = self._agent_id if changes["reply"] else None
        return self._made_step(
            graph, mutation, getattr(graph, spec.update_method)(updated),
            operation=f"update_{resource}",
            identifier=identifier,
            message=f"Updated {resource} {identifier!r}",
            before={name: current[name] for name in changes},
            note=note,
        )

    def _step_transition(
        self, graph: EpistemicGraphPort, mutation: Mutation, spec: ResourceSpec
    ) -> _Step:
        resource, identifier = mutation.resource, mutation.identifier
        if spec.transition_method is None:
            raise _Rejected(f"{resource!r} does not support status transitions")
        entity = self._require_entity(graph, resource, identifier)
        new_status = mutation.payload.get("status")
        status_type = status_enum_type(resource)
        try:
            target = status_type(serialize_value(new_status))
        except ValueError:
            allowed = ", ".join(repr(member.value) for member in status_type)
            raise _Rejected(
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
    ) -> _Step:
        resource, identifier = mutation.resource, mutation.identifier
        entity = self._require_entity(graph, resource, identifier)
        removed = entity_to_dict(entity)
        return _Step(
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
    ) -> _Step:
        resource, identifier = mutation.resource, mutation.identifier
        if resource != "analysis":
            raise _Rejected(f"Results are recorded on an analysis, not on {resource!r}")
        entity = self._require_entity(graph, resource, identifier)
        if mutation.payload.get("result") is None:
            raise _Rejected("A result is required")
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
    ) -> _Step:
        resource, identifier = mutation.resource, mutation.identifier
        if resource not in TARGETS:
            raise _Rejected(
                f"Only the verdict on a prediction, a hypothesis or an assumption can be "
                f"reviewed, not {resource!r}"
            )
        entity = self._require_entity(graph, resource, identifier)
        agrees = mutation.payload.get("agrees")
        if not isinstance(agrees, bool):
            raise _Rejected("Say whether you agree: 'agrees' is true or false")
        if not self._agent_id:
            raise _Rejected("A review needs the name of whoever gives it (--by NAME, or agent_id)")
        note = str(mutation.payload.get("note") or "").strip() or None
        if note is None and self._agent_rules:
            raise _Rejected(f"Say why you {'agree' if agrees else 'disagree'}: give a note")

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
            id=rid, agrees=agrees, note=note, by=self._agent_id, date=date.today(),
            reply=mine and mine.reply, replied_by=mine and mine.replied_by,
            **{resource: entity.id},
        )
        reviewed = (graph.remove_review(rid) if mine else graph).register_review(review)
        if resource == "prediction" and self._agent_id in parties(graph, entity):
            raise _Rejected(
                f"{self._agent_id!r} decided {identifier} or recorded evidence it rests on: "
                f"a review has to come from someone else"
            )
        what = (
            f"the verdict on {identifier!r} ({entity.status.value})" if resource == "prediction"
            else repr(identifier)
        )
        current = entity_to_dict(entity)
        return _Step(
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
    ) -> _Step:
        """Assemble a step whose entity is still in the graph afterwards."""
        entity = entity_to_dict(self._require_entity(graph, mutation.resource, identifier))
        if mutation.resource == "prediction" and mutation.payload.get("supersedes"):
            note = "; ".join(filter(None, (note, _replaced(previous, graph, entity["supersedes"]))))
        before = before or {}
        status = entity.get("status")
        invalidating = self._resource_spec(mutation.resource).invalidating_statuses
        return _Step(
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

    def _commit(
        self,
        steps: list[_Step],
        dry_run: bool,
        *,
        message: str,
        data: Mapping[str, object] | None,
    ) -> GatewayResult:
        """Enforce invariants on the outcome of the steps and commit it.

        Nothing changes if an invariant blocks the outcome, if ``dry_run``
        is ``True``, or if the transaction log cannot be written.
        Persistence (``repo.save()``) is NOT performed here. That belongs to
        ``EpistemeClient.save()``.
        """
        introduced, blocking = self._check(steps)
        if blocking:
            return self._blocked_result(blocking, introduced)

        tolerated = sum(1 for f in introduced if f.severity == Severity.CRITICAL)
        if tolerated:
            message += f"; {tolerated} CRITICAL finding(s) need attention as a result"
        if dry_run:
            message = f"Dry run, nothing was saved: {message}"
            return GatewayResult("ok", False, message, introduced, data=data)
        steps = [step for step in steps if step.graph is not step.previous]
        if not steps:
            return GatewayResult("ok", False, message, introduced, data=data)

        transaction_id: str | None = None
        unsaved = []
        for step in steps:
            changes = changes_between(step.previous, step.graph)
            if self._transaction_log is not None:
                try:
                    transaction_id = self._transaction_log.append(
                        step.operation,
                        step.identifier,
                        step.mutation.resource,
                        payload_hash=content_hash(step.mutation.payload),
                        agent_id=self._agent_id,
                        changes=changes,
                    )
                except OSError as exc:
                    return self._error_result(f"Could not write the transaction log: {exc}")
            unsaved.append(_Unsaved.of(step, transaction_id, changes))
        self._graph = steps[-1].graph
        self._unsaved.extend(unsaved)
        return GatewayResult("ok", True, message, introduced, transaction_id, data)

    def _check(self, steps: list[_Step]) -> tuple[list[Finding], list[Finding]]:
        """Validate the outcome of the steps against what was already true.

        Only CRITICAL findings the steps introduce can block. Otherwise one
        existing problem would freeze the graph, including against the very
        changes that would fix it. Findings that follow from recording that
        something is wrong do not block either (see
        ``ResourceSpec.invalidating_statuses``).

        Args:
            steps: The steps, in order.

        Returns:
            tuple: The findings the steps introduce, and those of them that
                block.
        """
        introduced = self._introduced(steps[0].previous, steps[-1].graph)
        excused: Counter = Counter()
        for step in steps:
            if step.invalidates:
                excused += Counter(map(_finding_key, self._introduced(step.previous, step.graph)))
        blocking = [
            f for f in introduced
            if f.severity == Severity.CRITICAL and not excused[_finding_key(f)]
        ]
        return introduced, blocking

    def _introduced(self, before: EpistemicGraphPort, after: EpistemicGraphPort) -> list[Finding]:
        """Return the findings that ``after`` has and ``before`` does not.

        Checks only what the change can reach when the validator can (see
        ``ChangeValidator``), and both graphs whole when it cannot.
        """
        validate_change = getattr(self._validator, "validate_change", None)
        if validate_change is not None:
            was, now = validate_change(before, after)
        else:
            was, now = self._validator.validate(before), self._validator.validate(after)
        return _new_findings(now, was)

    def _resource_spec(self, resource: str) -> ResourceSpec:
        """Look up the ``ResourceSpec`` for a canonical resource key.

        Raises:
            KeyError: If ``resource`` is not in ``RESOURCE_SPECS``.
        """
        return RESOURCE_SPECS[resource]

    def _require_entity(
        self, graph: EpistemicGraphPort, resource: str, identifier: object
    ) -> object:
        """Find an entity by resource key and string ID.

        Raises:
            _Rejected: If the resource is unknown or the entity is absent.
        """
        try:
            self.resolve_resource(resource)
        except KeyError as exc:
            raise _Rejected(exc.args[0]) from exc
        collection = getattr(graph, self._resource_spec(resource).collection_attr)
        entity = (
            collection.get(entity_id_type(resource)(identifier))
            if isinstance(identifier, str) else None
        )
        if entity is None:
            raise _Rejected(f"{resource} {identifier!r} not found")
        return entity

    def _build(self, resource: str, payload: Mapping[str, object]) -> object:
        """Construct the typed entity, or reject the payload."""
        try:
            return build_entity(resource, payload)
        except (TypeError, ValueError) as exc:
            raise _Rejected(f"Invalid payload: {exc}") from exc

    def _validate_payload(
        self,
        resource: str,
        payload: Mapping[str, object],
        *,
        partial: bool = False,
    ) -> list[Finding]:
        """Run schema validation if a ``PayloadValidator`` is configured.

        Args:
            resource: Canonical resource key (e.g. ``"hypothesis"``).
            payload: Inbound mutation payload to validate.
            partial: Whether the payload holds only changed fields.

        Returns:
            list[Finding]: Zero or more schema findings. Empty when
                no validator is configured or no issues are found.
        """
        if self._payload_validator is None:
            return []
        if partial:
            return self._payload_validator.validate(resource, payload, partial=True)
        return self._payload_validator.validate(resource, payload)

    def _require_valid_payload(
        self, resource: str, payload: Mapping[str, object], *, partial: bool = False
    ) -> None:
        """Reject the payload if schema validation finds anything CRITICAL."""
        findings = self._validate_payload(resource, payload, partial=partial)
        critical = [f for f in findings if f.severity == Severity.CRITICAL]
        if critical:
            details = "; ".join(f.message for f in critical)
            raise _Rejected(f"Payload validation failed: {details}", findings)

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

    @staticmethod
    def _result_mutation(
        identifier: str, result: object, git_sha: str | None, result_date: date | str | None
    ) -> Mutation:
        """Describe an analysis result, dating it today unless told otherwise."""
        return Mutation("record_result", "analysis", identifier, {
            "result": result,
            "git_sha": git_sha,
            "result_date": result_date or date.today(),
        })

    def _candidates(self, resource: str, filters: Mapping[str, object]) -> Iterable[str]:
        """Return the IDs of the entities that may match some filters, in order."""
        collection = getattr(self._graph, RESOURCE_SPECS[resource].collection_attr)
        links = forward_fields(resource)
        pieces = []
        for name, wanted in filters.items():
            for value in wanted if isinstance(wanted, list) else [wanted]:
                if isinstance(value, str) and name in links:
                    linked = collection.referrers((links[name], value))
                    return sorted(identifier for identifier, field in linked if field == name)
                if isinstance(value, str) and name not in reference_fields(resource):
                    pieces.append(json.dumps(value))
        return collection.likely(pieces)

    def _matches_filters(
        self,
        item: Mapping[str, object],
        filters: Mapping[str, object],
    ) -> bool:
        """Test whether a serialized entity dict matches all filter predicates.

        Matching semantics per field type:
        - ``list`` field vs filter value: field must contain the value, or
          every value if the filter is itself a list.
        - ``dict`` field vs filter value: field must be a superset of the
          filter mapping.
        - Scalar field: equality comparison.

        Args:
            item: Serialized entity dict (the candidate to test).
            filters: Key-value pairs that must all match for the item
                to be included.

        Returns:
            bool: ``True`` if every filter predicate matches the item.
        """
        for key, expected in filters.items():
            actual = item.get(key)
            if isinstance(actual, list):
                wanted = expected if isinstance(expected, list) else [expected]
                if not all(value in actual for value in wanted):
                    return False
            elif isinstance(actual, dict):
                if not isinstance(expected, dict):
                    return False
                if not all(actual.get(k) == v for k, v in expected.items()):
                    return False
            else:
                if actual != expected:
                    return False
        return True

    def _blocked_result(
        self, blocking: list[Finding], introduced: list[Finding]
    ) -> GatewayResult:
        """Construct the result for a mutation an invariant has blocked."""
        reasons = "; ".join(f"[{f.source}] {f.message}" for f in blocking[:3])
        if len(blocking) > 3:
            reasons += f"; and {len(blocking) - 3} more"
        return GatewayResult(
            status="BLOCKED",
            changed=False,
            message=f"Mutation blocked: {len(blocking)} CRITICAL finding(s): {reasons}",
            findings=introduced,
        )

    def _error_result(
        self,
        message: str,
        *,
        findings: list[Finding] | None = None,
    ) -> GatewayResult:
        """Construct an error ``GatewayResult``.

        Args:
            message: Human-readable error description.
            findings: Optional structured findings to include alongside
                the error message (e.g. schema violations).

        Returns:
            GatewayResult: Result with ``status="error"``,
                ``changed=False``, and the provided message and findings.
        """
        return GatewayResult(
            status="error",
            changed=False,
            message=message,
            findings=findings or [],
        )


_COUNTED = 200
"""How many matches to count beyond those that were asked for."""


def _some(
    matches: Iterable[object], message: str, limit: int | None, offset: int = 0,
    total: int | None = None,
) -> GatewayResult:
    """Return some of the matches, and how many there are.

    Args:
        matches: The matches. Not all are looked at if there are many more.
        message: What to say, with ``{}`` for how many there are.
        limit: At most this many. ``None`` for all.
        offset: How many to skip.
        total: How many there are, if that is known.
    """
    items, count, more = [], 0, False
    for match in matches:
        if limit is not None and count >= offset + limit:
            if total is not None:
                break
            if count == offset + limit + _COUNTED:
                more = True
                break
        elif count >= offset:
            items.append(match)
        count += 1
    if total is not None:
        count = total
    return GatewayResult(
        "ok", False, message.format(f"more than {count}" if more else count),
        data={"items": items, "count": count, **({"more": True} if more else {})},
    )


def _told(
    entry: Mapping[str, object], resource: str | None, identifier: str | None
) -> list[dict[str, object]]:
    """Return what a log entry says about the entities asked for.

    Without an ID, that is one item for what the operation was about. With
    one, it is an item if that entity was affected in any way.
    """
    changes = entry.get("changes") or {}
    about = f"{entry['resource_type']}/{entry['identifier']}"
    wanted = [about]
    if identifier is not None:
        wanted = [key for key in {about: None, **changes} if key.partition("/")[2] == identifier]
    items = []
    for key in wanted:
        kind = key.partition("/")[0]
        if resource is not None and kind != resource:
            continue
        visible = visible_changes(key, changes[key]) if key in changes else {}
        if key == about and entry["operation"].startswith("review_"):
            for other, change in changes.items():
                if other.startswith("review/"):
                    visible |= {"review": (None, other.partition("/")[2])}
                    visible |= visible_changes(other, change)
        if key != about and not visible:
            continue    # only its links to other entities were kept up
        items.append({
            "when": entry["timestamp"],
            "who": entry.get("agent_id"),
            "operation": entry["operation"],
            "resource": entry["resource_type"],
            "id": entry["identifier"],
            **({"reason": entry["reason"]} if entry.get("reason") else {}),
            "changes": {name: list(pair) for name, pair in visible.items()},
            "transaction_id": entry["transaction_id"],
        })
    return items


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
        _Rejected: If the claim is malformed, such as an empty range.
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
        raise _Rejected(str(exc)) from exc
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


_FORMERLY = {"hypothesis": "cid", "prediction": "pid", "assumption": "aid", "parameter": "pid"}
"""What version 0.3 called the ID that a query takes, by resource."""


def _replaced(before: EpistemicGraphPort, after: EpistemicGraphPort, pid: str) -> str:
    """Say what became of a prediction that another one supersedes."""
    was, now = (graph.predictions[pid].status.value for graph in (before, after))
    if was == now:
        return f"{pid} stays {now}: that verdict is final"
    return f"{pid} was {was} and is {now} now"


def _finding_key(finding: Finding) -> tuple[Severity, str, str]:
    return finding.severity, finding.source, finding.message


def _new_findings(after: list[Finding], before: list[Finding]) -> list[Finding]:
    """Return the findings in ``after`` that ``before`` does not account for."""
    remaining = Counter(map(_finding_key, before))
    new = []
    for finding in after:
        key = _finding_key(finding)
        if remaining[key]:
            remaining[key] -= 1
        else:
            new.append(finding)
    return new


__all__ = ["QUERY_SPECS", "RESOURCE_SPECS", "Gateway", "GatewayResult", "Mutation"]
