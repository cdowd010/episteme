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
  - Batches, all or nothing or as much as is sound, and replaying unsaved
    changes onto a newer graph.

Not responsible for:
  - Persistence. That belongs to EpistemeClient via GraphRepository.
  - Prose sync, view rendering, or any I/O of its own.
  - Formatting human CLI output.

Every change, single or batched, takes the same route: a ``Stepper`` works out
the new graph for one mutation (``_steps.py``), and ``_check`` decides whether
the outcome may be committed.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from ._batches import Done, LeftOut, read_entries, said_once, told_once, work_out
from ._gateway_catalog import QUERY_SPECS, RESOURCE_SPECS, spec_of
from ._gateway_results import GatewayResult, Mutation, Rejected
from ._reading import (
    matching, moment, news, on_list, require_entity, require_fields, some, told, worked_on,
)
from ._steps import Step, Stepper, result_mutation, reviewable
from .agent_rules import HAS_TO_SAY
from .scripts import ScriptValidator
from .schema import describe_queries, describe_resource, describe_resources
from .search import search
from .seen import Seen
from .validate import validate_project
from ..epistemic.codec import (
    COLLECTIONS, content_hash, entity_to_dict, normalize_payload, serialize_value,
)
from ..epistemic.history import Changes, changes_between
from ..epistemic.ports import (
    EpistemicGraphPort,
    FileVersions,
    GraphReader,
    GraphValidator,
    PayloadValidator,
    TransactionLog,
)
from ..epistemic.types import Finding, Severity


@dataclass(frozen=True)
class _Unsaved:
    """What has to be remembered about a committed step in order to replay it."""

    mutation: Mutation
    before: Mapping[str, object]
    identifier: str
    transaction_id: str | None
    changes: Changes

    @classmethod
    def of(cls, step: Step, transaction_id: str | None, changes: Changes) -> _Unsaved:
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
        seen: Seen | None = None,
        files: FileVersions | None = None,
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
            seen: What the agent has seen of the record. If given, a change
                that would replace anything else is refused.
            files: Where the scripts of the analyses are. If given, results
                are noted along with the version of the script that gave them.
        """
        self._graph = graph
        self._validator = validator
        self._stepper = Stepper(payload_validator, agent_id, agent_rules, files)
        self._scripts = ScriptValidator(files) if files is not None else None
        self._transaction_log = transaction_log
        self._agent_id = agent_id
        self._agent_rules = agent_rules
        self._seen = seen
        self._unsaved: list[_Unsaved] = []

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

    def validate(
        self, extra_validators: Iterable[GraphValidator] = (), *, thorough: bool = True
    ) -> list[Finding]:
        """Say everything there is to find in the graph as it is.

        Args:
            extra_validators: Further checks to run.
            thorough: Whether to go through the graph even if storage has
                kept the findings, and through the scripts of the analyses.

        Returns:
            list[Finding]: Broken links, what the domain checks find, scripts
                that have changed, and any extras.
        """
        scripts = (self._scripts,) if thorough and self._scripts is not None else ()
        return validate_project(self._graph, (*scripts, *extra_validators), thorough=thorough)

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
        spec_of(resource)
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
        return self._apply_one(result_mutation(identifier, result, git_sha, result_date), dry_run)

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
        return self._apply_all([Mutation("record_run", "analysis", analysis_id, {
            "result": result, "git_sha": git_sha, "result_date": result_date,
            "observations": observations,
        })], dry_run=dry_run)

    def apply(
        self,
        mutations: Iterable[Mutation | Mapping[str, object]],
        *,
        together: bool = True,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Apply several mutations as one: all of them, or none.

        Later mutations see the effect of earlier ones, and invariants are
        checked once on the outcome. That makes it possible to register
        entities that are only valid together.

        Args:
            mutations: The mutations in order, as ``Mutation`` objects or
                mappings (see ``Mutation.read``).
            together: Whether one that is refused stops the rest. If not, it
                is left out, along with whatever rests on it.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``data["items"]`` has one entry per mutation, and
                for a run one more per observation. ``data["left_out"]`` says
                what was refused, and why: all of it, also if nothing was
                applied. The status is ``"partial"`` if only some was.
        """
        return self._apply_all(mutations, together=together, dry_run=dry_run)

    def review(
        self,
        identifier: str,
        agrees: bool,
        note: str | None = None,
        *,
        found: object = None,
        resource: str | None = None,
        dry_run: bool = False,
    ) -> GatewayResult:
        """Record what someone makes of a verdict, or their objection to something else.

        A review of a verdict has to come from someone other than whoever
        decided it or recorded the evidence it cites, and no longer counts
        when the verdict changes. A hypothesis, an assumption or a discovery
        can only be objected to. Each review is kept. Giving another one of
        the same verdict replaces one's own.

        Args:
            identifier: ID of a decided prediction, a hypothesis, an
                assumption or a discovery.
            agrees: Whether the reviewer agrees.
            note: Why. Required to disagree, and for agents also to agree.
            found: What the reviewer got on checking the verdict themselves,
                to compare with what was observed.
            resource: Which kind of thing the ID is of. Only needed if there
                are two things by that name, and it is not the prediction.
            dry_run: If ``True``, validate without mutating the graph.

        Returns:
            GatewayResult: ``data["resource"]`` is the review.
                ``status="error"`` without a name for the reviewer, or from
                someone who took part in the verdict.
        """
        return self._apply_one(
            Mutation(
                "review", resource or "", identifier,
                {"agrees": agrees, "note": note, "found": found},
            ),
            dry_run,
        )

    def reviewable(self, identifier: str) -> str:
        """Return which kind of thing that can be reviewed an ID is of.

        Args:
            identifier: ID of a prediction, hypothesis, assumption or discovery.

        Returns:
            str: Its resource key. ``"prediction"`` if there is no such thing.
        """
        return reviewable(self._graph, identifier)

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
        found = next((
            finding for thorough in (False, True)
            for finding in self.validate(thorough=thorough) if finding.code == code
        ), None)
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
            entity = require_entity(self._graph, resource, identifier)
        except Rejected as exc:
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
        section: str | None = None, limit: int | None = None, offset: int = 0,
    ) -> GatewayResult:
        """List some of the entities of a resource type, as ``list`` does.

        Args:
            resource: Canonical resource key.
            filters: Field-value pairs to match.
            section: Only what is on this list, such as ``"awaiting_review"``,
                in the order it has there (see ``epistemic.overview.LISTS``).
            limit: At most this many.
            offset: How many to skip.

        Returns:
            GatewayResult: As ``list`` does. If there are many more than asked
                for, not all are counted: ``data["more"]`` then says that
                there are more than ``data["count"]``.
        """
        try:
            collection = getattr(self._graph, COLLECTIONS[resource])
            require_fields(resource, filters or {}, "filter")
            among = on_list(self._graph, resource, section) if section is not None else None
        except (KeyError, Rejected) as exc:
            return self._error_result(exc.args[0])
        wanted = normalize_payload(filters or {})
        return some(
            matching(self._graph, resource, wanted, among),
            f"Listed {{}} {resource}(s)", limit, offset,
            total=None if wanted else len(collection if among is None else among),
        )

    def search(
        self, text: str, resource: str | None = None, *,
        limit: int | None = None, offset: int = 0,
    ) -> GatewayResult:
        """Find entities by the words in them.

        Args:
            text: Words that all have to occur, in any order.
            resource: Only this kind of entity.
            limit: At most this many.
            offset: How many to skip.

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
        return some(search(self._graph, text, resource), "Found {} match(es)", limit, offset)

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
            found = require_entity(self._graph, spec.takes, identifier)
        except Rejected as exc:
            return self._error_result(exc.message)

        result = getattr(self._graph, spec.method_name)(found.id)
        return GatewayResult(
            status="ok",
            changed=False,
            message=f"Query {query_type!r} completed",
            data={"result": serialize_value(result)},
        )

    def describe(self, resource: str | None = None, *, full: bool = True) -> GatewayResult:
        """Describe what can be recorded and asked, for discovery by agents.

        Args:
            resource: Canonical resource key, or ``None`` for an overview.
            full: Describe every field, not only those that are often needed.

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
        required = HAS_TO_SAY.get(resource, ()) if self._agent_rules else ()
        return GatewayResult(
            "ok", False, f"Described {resource}",
            data=describe_resource(resource, required, full=full),
        )

    def history(
        self,
        identifier: str | None = None,
        *,
        resource: str | None = None,
        agent_id: str | None = None,
        since: date | str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> GatewayResult:
        """Show what was changed, when, and by whom.

        Changes that were made before the log kept old and new values are
        listed without them. They come in the order they were saved in, which
        need not be the order they were made in.

        Args:
            identifier: Only changes that affected the entity with this ID.
            resource: Only changes to this kind of entity.
            agent_id: Only changes by this person or agent.
            since: Only changes from this date or time on.
            limit: At most this many, the latest ones.
            offset: How many of the latest to skip.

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
        try:
            start = moment(since) if since is not None else ""
        except Rejected as exc:
            return self._error_result(exc.message)
        changes = (
            item
            for entry in self._transaction_log.latest(identifier, agent_id)
            if (agent_id is None or entry.get("agent_id") == agent_id)
            and str(entry["timestamp"]) >= start
            for item in reversed(told(entry, resource, identifier))
        )
        found = some(changes, "Found {} change(s)", limit, offset)
        if identifier is not None and not found.data["count"]:
            return self._error_result(f"No change to {identifier!r} is on record")
        return found

    def news(
        self, *, since: date | str | None = None, limit: int | None = None
    ) -> GatewayResult:
        """Show what others have done to what this session's agent has worked on.

        Args:
            since: From this date or time on. By default, since the agent's
                own last change.
            limit: At most this many, the latest ones.

        Returns:
            GatewayResult: ``data["items"]`` as ``history`` gives them, each
                with the IDs of what it ``concerns``. ``data["reader"]`` is
                whom it is for, and ``data["worked_on"]`` what they have
                worked on, as ``"<resource>/<id>"``. All of them empty
                without an ``agent_id`` or a log.
        """
        log, reader = self._transaction_log, self._agent_id
        try:
            start = moment(since) if since is not None else None
        except Rejected as exc:
            return self._error_result(exc.message)
        known = worked_on(log, reader) if log is not None and reader else frozenset()
        found = some(
            news(log, self._graph, reader, known, start), "{} change(s) concern you", limit
        )
        found.data |= {"reader": reader, "worked_on": known}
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
        steps: list[Step] = []
        current = graph
        for original in self._unsaved:
            mutation = original.mutation
            what = f"{mutation.verb} {mutation.resource} {original.identifier!r}"
            if mutation.verb == "restore":
                return self._error_result(f"Conflict: {what} would discard newer changes")
            try:
                step = self._stepper.step(current, mutation)
            except Rejected as exc:
                refused = self._error_result(
                    f"Conflict: {what}: {exc.message}", findings=exc.findings
                )
                made = "review" if mutation.verb == "review" else mutation.resource
                name = mutation.payload.get("id")
                if (
                    mutation.verb in ("register", "review")
                    and self._stepper.named(made, name)
                    and name in getattr(graph, COLLECTIONS[made])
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
        step = Step(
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
        introduced, _ = self._check([step])     # a snapshot was valid once, so nothing blocks it
        return self._commit([step], introduced, False, message=step.message, data=None)

    # ── Private helpers ───────────────────────────────────────────

    def _apply_one(self, mutation: Mutation, dry_run: bool) -> GatewayResult:
        """Run a single mutation through the shared commit path."""
        try:
            [step] = self._steps(self._graph, mutation)
        except Rejected as exc:
            return _refusal(exc)
        introduced, blocking = self._check([step])
        if blocking:
            return self._blocked_result(blocking, introduced)
        message = "; ".join([step.message, *step.notes])
        return self._commit(
            [step], introduced, dry_run, message=message, data={"resource": step.entity}
        )

    def _apply_all(
        self, mutations: Iterable[Mutation | Mapping[str, object]], *,
        together: bool = True, dry_run: bool = False,
    ) -> GatewayResult:
        """Run several mutations through the shared commit path, as one."""
        entries, refused = read_entries(mutations)
        if not entries:
            return self._error_result("No mutations to apply")
        while True:
            done, left_out = work_out(self._graph, entries, self._steps, refused)
            steps = [step for each in done for step in each.steps]
            introduced, blocking = self._check(steps) if steps else ([], [])
            if together or not blocking:
                break
            refused = {**refused, **self._behind(blocking, done)}

        if left_out and (together or not done):
            return _all_refused(left_out, alone=len(entries) == 1)
        if blocking:
            return self._blocked_result(blocking, introduced)
        data: dict[str, object] = {"items": [
            {
                "verb": step.mutation.verb,
                "resource_type": "review" if step.mutation.verb == "review"
                else step.mutation.resource,
                "resource": step.entity,
            }
            for step in steps
        ]}
        message = "; ".join([
            f"Applied {len(steps)} mutation(s)",
            *said_once((step.identifier, note) for step in steps for note in step.notes),
        ])
        if left_out:
            data["left_out"] = told_once(left_out)
            message = f"{len(left_out)} of {len(entries)} left out, see left_out. {message}"
        result = self._commit(steps, introduced, dry_run, message=message, data=data)
        if left_out and result.status == "ok":
            result.status = "partial"
        return result

    def _steps(self, graph: EpistemicGraphPort, mutation: Mutation) -> list[Step]:
        """Work out what was asked for, unless it would undo what the agent has not seen.

        Raises:
            Rejected: If it is refused, for whatever reason.
        """
        steps = self._stepper.steps(graph, mutation)
        unseen = self._seen.overlooked(self._graph, [mutation]) if self._seen is not None else {}
        if unseen:
            for (resource, identifier), present in unseen.items():
                self._seen.note(resource, {"id": identifier, **present}, present)
            raise Rejected(
                "Nothing was saved: this would replace something you have not seen. `now` has "
                "what is there. If your change still makes sense, make it again",
                status="conflict",
                data={"now": {identifier: present for (_, identifier), present in unseen.items()}},
            )
        return steps

    def _behind(self, blocking: list[Finding], done: list[Done]) -> dict[int, Rejected]:
        """Return the entries of a batch that an invariant refuses, by number.

        That is for each finding the last entry that gives rise to it. An
        earlier one may only have been the occasion.
        """
        gives_rise = {
            each.entry.number: set(map(_finding_key, self._introduced(
                each.steps[0].previous, each.steps[-1].graph
            )))
            for each in done
        }
        behind: dict[int, list[Finding]] = {}
        for finding in blocking:
            number = max(
                (n for n, found in gives_rise.items() if _finding_key(finding) in found),
                default=done[-1].entry.number,
            )
            behind.setdefault(number, []).append(finding)
        return {
            number: Rejected(_told_apart(findings), findings, status="BLOCKED")
            for number, findings in behind.items()
        }

    def _commit(
        self,
        steps: list[Step],
        introduced: list[Finding],
        dry_run: bool,
        *,
        message: str,
        data: Mapping[str, object] | None,
    ) -> GatewayResult:
        """Commit steps that no invariant blocks, and log them.

        Nothing changes if ``dry_run`` is ``True``, or if the transaction log
        cannot be written. Persistence (``repo.save()``) is NOT performed here.
        That belongs to ``EpistemeClient.save()``.

        Args:
            steps: The steps, in order.
            introduced: What they newly give rise to (see ``_check``).
            dry_run: Whether to leave everything as it is.
            message: What to say if it works.
            data: What to return with it.
        """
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
        if self._seen is not None:
            for step in steps:
                self._seen.wrote(step.mutation, step.entity)
        return GatewayResult("ok", True, message, introduced, transaction_id, data)

    def _check(self, steps: list[Step]) -> tuple[list[Finding], list[Finding]]:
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

    def _introduced(self, before: GraphReader, after: GraphReader) -> list[Finding]:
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


    def _blocked_result(
        self, blocking: list[Finding], introduced: list[Finding]
    ) -> GatewayResult:
        """Construct the result for a mutation an invariant has blocked."""
        return GatewayResult("BLOCKED", False, _told_apart(blocking), introduced)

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


_FORMERLY = {"hypothesis": "cid", "prediction": "pid", "assumption": "aid", "parameter": "pid"}
"""What version 0.3 called the ID that a query takes, by resource."""


def _refusal(refused: Rejected) -> GatewayResult:
    """Return the result for something that was refused."""
    return GatewayResult(refused.status, False, refused.message, refused.findings, data=refused.data)


def _all_refused(left_out: list[LeftOut], *, alone: bool) -> GatewayResult:
    """Return the result for a batch of which nothing was applied, with every reason."""
    worst = next((each for each in left_out if each.refusal.status != "conflict"), None)
    if worst is None:       # nothing is wrong with it but that the agent has not looked
        now = {name: value for each in left_out for name, value in each.refusal.data["now"].items()}
        return GatewayResult("conflict", False, left_out[0].refusal.message, data={"now": now})
    return GatewayResult(
        "BLOCKED" if all(each.refusal.status == "BLOCKED" for each in left_out) else "error", False,
        left_out[0].refusal.message if alone else "; ".join(
            said_once((str(each.entry), each.refusal.message) for each in left_out)
        ),
        [finding for each in left_out for finding in each.refusal.findings],
        data={"left_out": told_once(left_out)} if len(left_out) > 1 else None,
    )


def _told_apart(blocking: list[Finding]) -> str:
    """Say which findings block a change, and how many more there are."""
    reasons = "; ".join(f"[{f.source}] {f.message}" for f in blocking[:3])
    if len(blocking) > 3:
        reasons += f"; and {len(blocking) - 3} more"
    return f"Mutation blocked: {len(blocking)} CRITICAL finding(s): {reasons}"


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
