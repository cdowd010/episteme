"""MCP tools over the gateway.

Agents get the verbs people have, under the same invariants and lifecycle
rules, and under the stricter ones in ``controlplane/agent_rules.py``: an
agent's account of its own work should not have to be taken on trust.

Each call opens the graph, does its work, and saves. Between calls, only what
the agent has seen is remembered, so several agents and people can work on one
graph at a time without undoing what the others did.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from hashlib import sha256
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from ... import __version__
from ...client import EpistemeClient, SaveConflictError, connect
from ...config import build_context, validate_workspace
from ...controlplane.gateway import (
    QUERY_SPECS, RESOURCE_SPECS, Gateway, GatewayResult, Mutation,
)
from ...controlplane.seen import Seen
from ...controlplane.similar import similar
from ...epistemic.codec import get_entity_class, serialize_value
from ...epistemic.types import HypothesisId, Severity
from ...views.evidence import describe_evidence, evidence_summary
from ...views.health import (
    format_grouped, format_health_dict, summarize_findings,
)
from ...views.brief import brief, format_brief

_INSTRUCTIONS = """\
Episteme keeps a research project's reasoning as a graph: hypotheses rest on \
assumptions, predictions follow from hypotheses, and observations bear on \
predictions. It checks every change and says what is missing or inconsistent. \
It does not run analyses.

- Start each session with `status`: what was found, what the project holds and \
what it has dropped, open objections, what awaits evidence, a verdict or a \
review, the problems, and what changed lately. Call `search` to find what is \
there already.
- Call `describe` with a resource before writing one, to learn its fields. \
Give an `id` that says what it stands for, such as "H-runoff-feeds-algae". \
Without one, it is made from the text. Never number them.
- If a reply has `similar` entries, read them. If one says the same, remove \
yours and go on with that one.
- Replies leave out what is empty: a field that is not there has no value, and \
no `findings` means there are none.
- Every write returns `findings`: what that change newly gave rise to. Treat a \
WARNING as a question to settle, not as noise. `status` is "ok", "error" (bad \
input), "BLOCKED" (it would break an invariant) or "conflict" (someone else \
changed the same thing, or you would replace what you have not seen: read what \
is there now, and then decide). Only "ok" was saved.
- Record what did not work out as readily as what did. Recording bad news \
(refuted, retracted, falsified) is never blocked by the problems it causes \
further on.
- Use `transition` for what turned out to be wrong, which keeps the history. \
`remove` is only for entries made by mistake.
- Write a prediction's `predicted` so that it can be checked: a range such as \
"< 0.03" or "between 0.1 and 0.2", "0.15 ± 0.01", or true or false. Episteme \
then says whether an outcome meets it, and refuses a verdict that it \
contradicts. Units belong in `observable`.
- Say in `evidence_kind` whether you made the prediction before you knew the \
outcome (novel_prediction), after (retrodiction), or fitted to it \
(fit_consistency).
- `inconclusive` is the verdict when the evidence cannot tell. `stressed` is \
for real tension. A verdict takes `observed` from the evidence it cites.
- Evidence fixes things. Once an observation bears on a prediction, neither its \
value nor what the prediction claimed can be changed.
- A verdict awaits review by someone else. With `review` you can agree with \
the verdicts of others, or object to them, to hypotheses and to assumptions. An \
objection stays open until whoever raised it withdraws it, so answer those that \
concern you: `set` the `reply` of the review.\
"""

_WRITING_INSTRUCTIONS = """

A WARNING that is all right as it is can be accepted, but only by a person. \
Give them its `code` and your reason: `episteme accept CODE --reason "..."`.

When you are stuck on a CRITICAL finding, choose one: retract the hypothesis, \
register a dead_end saying what was tried and why it failed, register a \
replacement, or leave it as it is and raise it with a person. A new prediction \
names the one it replaces in `supersedes`. For a hypothesis, register the new \
one, then set the old one to "revised", with `superseded_by`.\
"""

_READ_ONLY_INSTRUCTIONS = """

This server is read-only: your part is to review. Look for stale analyses, \
verdicts that await review, and conclusions that rest on untested assumptions. \
Report what you find to whoever can act on it.\
"""

_READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_ADDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
_CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

Resource = Annotated[
    str, Field(description="Kind of entity", json_schema_extra={"enum": sorted(RESOURCE_SPECS)})
]
Query = Annotated[
    str, Field(description="Name of the query", json_schema_extra={"enum": sorted(QUERY_SPECS)})
]
Fields = Annotated[
    dict[str, Any], Field(description="Field values by name. `describe` lists the fields.")
]
Limit = Annotated[int, Field(description="At most this many", ge=1)]
DryRun = Annotated[bool, Field(description="Check the change and report, without making it")]


_ATTEMPTS = 10
"""How often to go for another ID when agents register things of the same name at once."""


def build_server(
    workspace: Path | str = ".",
    *,
    agent_id: str | None = None,
    read_only: bool = False,
) -> MCPServer:
    """Build the MCP server for one workspace.

    Args:
        workspace: Folder holding the project.
        agent_id: Identity recorded on everything written through the server.
            Required unless it is read-only.
        read_only: Leave out every tool that writes.

    Returns:
        MCPServer: The server, ready to ``run``.
    """
    if not read_only and not agent_id:
        raise ValueError("A server that can write needs an agent_id")
    server = MCPServer(
        "episteme",
        version=__version__,
        instructions=_INSTRUCTIONS
        + (_READ_ONLY_INSTRUCTIONS if read_only else _WRITING_INSTRUCTIONS),
        log_level="WARNING",
    )
    tools = _Tools(Path(workspace).resolve(), agent_id)

    def offer(annotations: ToolAnnotations, **named: Callable[..., dict[str, Any]]) -> None:
        for name, tool in named.items():
            server.tool(name=name, annotations=annotations)(tool)

    offer(
        _READS,
        describe=tools.describe, get=tools.get, list=tools.list_entities, query=tools.query,
        search=tools.search, evidence=tools.evidence, status=tools.status,
        validate=tools.validate, history=tools.history,
    )
    if not read_only:
        offer(_ADDS, register=tools.register, record_run=tools.record_run, review=tools.review)
        offer(
            _CHANGES,
            set=tools.set_fields, transition=tools.transition, remove=tools.remove,
            apply=tools.apply,
        )
    return server


class _Tools:
    """The tools. Their signatures and docstrings are what agents see."""

    def __init__(self, workspace: Path, agent_id: str | None) -> None:
        self._workspace = workspace
        self._agent_id = agent_id
        self._seen = Seen()

    # ── Reading ───────────────────────────────────────────────────

    def describe(self, resource: Resource | None = None) -> dict[str, Any]:
        """Describe a resource: its fields, allowed values, and status transitions.

        Without a resource, say what each resource and each query is for.
        """
        return self._call(lambda gateway: gateway.describe(resource), needs_project=False)

    def get(self, resource: Resource, id: str) -> dict[str, Any]:
        """Get one entity by ID, with all of its fields."""
        def found(gateway: Gateway) -> GatewayResult:
            result = gateway.get(resource, id)
            if result.status == "ok":
                self._seen.note(resource, result.data["resource"])
                result.data = {"resource": _held(result.data["resource"])}
            return result
        return self._call(found)

    def list_entities(
        self,
        resource: Resource,
        filters: Annotated[dict[str, Any], Field(
            description="Field values to match, e.g. {\"status\": \"pending\"}. "
                        "For list fields: values it must contain."
        )] = {},  # noqa: B006 (never mutated)
        only: Annotated[list[str], Field(
            description="Fields to return, e.g. [\"id\", \"depends_on\"]. "
                        "When empty, those that say what it is about."
        )] = [],  # noqa: B006
        limit: Limit = 50,
        offset: Annotated[int, Field(description="How many to skip", ge=0)] = 0,
    ) -> dict[str, Any]:
        """List entities of one kind, in short. `get` has all there is about one."""
        def listed(gateway: Gateway) -> GatewayResult:
            result = gateway.page(resource, filters, limit=limit, offset=offset)
            if result.status != "ok":
                return result
            names = only or ["id", *RESOURCE_SPECS[resource].brief]
            unknown = sorted(set(names) - set(get_entity_class(resource).__dataclass_fields__))
            if unknown:
                return _refused(f"{resource} has no field(s) {', '.join(unknown)}")
            for item in result.data["items"]:
                self._seen.note(resource, item, names)
            result.data["items"] = [
                _held({name: item[name] for name in names}) for item in result.data["items"]
            ]
            return _part(result, offset)
        return self._call(listed)

    def search(
        self,
        text: Annotated[str, Field(description="Words that all have to occur, in any order")],
        resource: Annotated[Resource | None, Field(description="Only this kind of entity")] = None,
        limit: Limit = 20,
    ) -> dict[str, Any]:
        """Find entities by the words in them, e.g. before registering something similar."""
        def searched(gateway: Gateway) -> GatewayResult:
            return _part(gateway.search(text, resource, limit=limit))
        return self._call(searched)

    def query(
        self,
        name: Query,
        params: Annotated[dict[str, str], Field(
            description="The ID it takes, by its resource, e.g. {\"prediction\": \"P-runoff\"}. "
                        "`describe` without a resource says which that is."
        )],
    ) -> dict[str, Any]:
        """Follow the graph's links, e.g. everything a prediction's refutation would affect."""
        def asked(gateway: Gateway) -> GatewayResult:
            result = gateway.query(name, **params)
            if result.status != "ok":
                return result
            lengths: dict[str, int] = {}
            found = _shortened(result.data["result"], "result", lengths)
            message = result.message + "".join(
                f". {place} shows {_LONGEST} of {length}" for place, length in lengths.items()
            )
            return GatewayResult("ok", False, message, data={"result": found})
        return self._call(asked)

    def evidence(self, hypothesis_id: str) -> dict[str, Any]:
        """Show how a hypothesis stands: predictions, observations, assumptions, analyses.

        `own` has the predictions made from it, and `inherited` those of
        hypotheses that depend on it. `fitted` predictions agree with data
        they were tuned to, so do not count them as tests that were passed.
        Only the groups in `independent_lines` are independent of each other.
        """
        def summarized(gateway: Gateway) -> GatewayResult:
            found = gateway.get("hypothesis", hypothesis_id)
            if found.status != "ok":
                return found
            summary = evidence_summary(gateway.graph, HypothesisId(hypothesis_id))
            data = {
                name: _held(part) if isinstance(part, dict)
                else [_held(item) if isinstance(item, dict) else item for item in part]
                if isinstance(part, list) else part
                for name, part in serialize_value(summary).items()
            }
            return GatewayResult("ok", False, describe_evidence(summary), data=_held(data))
        return self._call(summarized)

    def status(self) -> dict[str, Any]:
        """Say where the project stands. Call it first in every session.

        What was found, the aims, the hypotheses with their evidence, those
        that were dropped and why, open objections, predictions awaiting
        evidence or a verdict, verdicts awaiting review, problems, dead ends,
        and recent changes. Each list shows the first few, and `more_...` says
        how many more there are. A `source` says whose claim something is.
        """
        def summarized(client: EpistemeClient) -> GatewayResult:
            summary = brief(client.gateway.graph, client.validate(), client.history(limit=5).data)
            return GatewayResult("ok", False, summary.headline, data=format_brief(summary))
        return self._session(summarized)

    def validate(
        self,
        min_severity: Literal["INFO", "WARNING", "CRITICAL"] = "INFO",
        id: Annotated[str | None, Field(description="Only findings about this entity")] = None,
        limit: Limit = 30,
    ) -> dict[str, Any]:
        """Run every check on the graph. Reports all open findings, the worst first.

        Findings that say the same about several entities come as one, with
        their first `sources`. The counts are of the whole project. `accepted`
        findings are not listed: `list` the resource `acceptance` to see them.
        """
        def validated(client: EpistemeClient) -> GatewayResult:
            report = summarize_findings(client.validate(include_accepted=True))
            wanted = [
                f for f in report.findings
                if f.severity.value >= Severity[min_severity].value
                and (id is None or id == f.source.partition("/")[2])
            ]
            grouped = format_grouped(wanted, named=20)
            data = {**format_health_dict(report), "findings": grouped[:limit]}
            message = f"Project is {report.overall}"
            if len(grouped) > limit:
                message += f". Showing {limit} of {len(grouped)} kinds of finding"
            return GatewayResult("ok", False, message, data=data)
        return self._session(validated)

    def history(
        self,
        id: Annotated[str | None, Field(description="Only what happened to this entity")] = None,
        agent_id: Annotated[str | None, Field(description="Only changes by this agent")] = None,
        since: Annotated[str | None, Field(description="Only from this date on (YYYY-MM-DD)")] = None,
        limit: Limit = 20,
        full: Annotated[bool, Field(description="Every field, and long texts whole")] = False,
    ) -> dict[str, Any]:
        """Show what was changed, when, and by whom, latest first, with old and new values."""
        def told(gateway: Gateway) -> GatewayResult:
            result = _part(gateway.history(id, agent_id=agent_id, since=since, limit=limit))
            if result.status == "ok" and not full:
                items = [_in_short(item, id) for item in result.data["items"]]
                if items != result.data["items"]:
                    result.data = {**result.data, "items": items}
                    result.message += ". Shortened: `full` shows everything"
            return result
        return self._call(told)

    # ── Writing ───────────────────────────────────────────────────

    def register(
        self, resource: Resource, fields: Fields, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Register a new entity.

        If the reply has `similar` entries, look whether one of them says the
        same. If so, `remove` yours and go on with that one. For what came out
        of an analysis you ran, use `record_run`.
        """
        return self._write(
            lambda gateway: gateway.register(resource, fields, dry_run=dry_run),
            [Mutation("register", resource, payload=fields)],
        )

    def record_run(
        self,
        analysis_id: Annotated[str, Field(description="ID of the registered analysis you ran")],
        result: Annotated[Any, Field(description="What it returned, whether expected or not")],
        description: Annotated[str | None, Field(
            description="What was observed, in words. Leave out when giving `observations`"
        )] = None,
        predictions: Annotated[list[str], Field(
            description="IDs of the predictions it bears on, for or against"
        )] = [],  # noqa: B006
        observation_id: Annotated[str | None, Field(
            description="ID for the new observation. Without one, it is made from the description."
        )] = None,
        observation: Annotated[dict[str, Any], Field(
            description="Further observation fields, such as `uncertainty`, `methodology`, "
                        "`experiment`. `value` defaults to the result."
        )] = {},  # noqa: B006
        observations: Annotated[list[dict[str, Any]], Field(
            description="When the run measured several things: one entry each, with "
                        "`description`, `value`, `predictions` and any other fields. "
                        "In place of description, predictions, observation_id and observation."
        )] = [],  # noqa: B006
        git_sha: Annotated[str | None, Field(
            description="Commit of the analysis code. Defaults to a hash of the file at the "
                        "`path` of the analysis"
        )] = None,
        result_date: Annotated[str | None, Field(
            description="When it ran (YYYY-MM-DD). Defaults to today."
        )] = None,
        dry_run: DryRun = False,
    ) -> dict[str, Any]:
        """Record that you ran an analysis, and what you observed. Do this for every run.

        Stores the result on the analysis and registers preliminary
        observations, all or none.
        """
        if observations:
            if description or predictions or observation_id or observation:
                return _envelope(_refused(
                    "Give observations, or description and predictions for one, not both"
                ))
            fields: Any = observations
        elif not description:
            return _envelope(_refused("Say what was observed: give a description, or observations"))
        else:
            fields = {
                "id": observation_id, "description": description, "predictions": predictions,
                **observation,
            }
        def recorded(gateway: Gateway) -> GatewayResult:
            analysis = gateway.graph.analyses.get(analysis_id)
            version = git_sha or (analysis and _file_hash(self._workspace, analysis.path))
            return gateway.record_run(
                analysis_id, result, fields,
                git_sha=version, result_date=result_date, dry_run=dry_run,
            )
        return self._write(recorded)

    def set_fields(
        self, resource: Resource, id: str, fields: Fields, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Change fields of an entity. Fields left out stay as they are; null clears one.

        To adjudicate a prediction, set `status`, `observed`,
        `observed_uncertainty` and `adjudication_rationale` in one call. The
        rationale is {"text": why, "evidence_refs": [observation IDs]}. Cite
        all of the evidence, including what speaks against your decision.
        """
        return self._write(
            lambda gateway: gateway.set(resource, id, fields, dry_run=dry_run),
            [Mutation("set", resource, id, fields)],
        )

    def review(
        self,
        id: Annotated[str, Field(
            description="ID of a decided prediction, or of a hypothesis or assumption you object to"
        )],
        agrees: Annotated[bool, Field(
            description="Whether you agree. A hypothesis or assumption can only be objected to."
        )],
        reason: Annotated[str, Field(
            description="Why, having looked at the claim, the outcome and the evidence"
        )],
        dry_run: DryRun = False,
    ) -> dict[str, Any]:
        """Say whether you agree with someone else's verdict, or object to a hypothesis or assumption.

        Not for verdicts you made or whose evidence you recorded. Look at the
        prediction and its observations with `get` first. An objection stays
        open until you withdraw it (`transition` the review to "withdrawn"),
        or what it is about changes. To answer one that concerns you, `set`
        the review's `reply`.
        """
        return self._write(
            lambda gateway: gateway.review(id, agrees, reason, dry_run=dry_run),
            [Mutation("review", "review", id)],
        )

    def transition(
        self, resource: Resource, id: str, status: str, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Move an entity to a new status. `describe` lists the transitions allowed."""
        return self._write(
            lambda gateway: gateway.transition(resource, id, status, dry_run=dry_run),
            [Mutation("transition", resource, id, {"status": status})],
        )

    def remove(self, resource: Resource, id: str, dry_run: DryRun = False) -> dict[str, Any]:
        """Remove an entity that was entered by mistake.

        For something that turned out to be wrong, use `transition`.
        """
        return self._write(
            lambda gateway: gateway.remove(resource, id, dry_run=dry_run),
            [Mutation("remove", resource, id)],
        )

    def apply(
        self,
        mutations: Annotated[list[dict[str, Any]], Field(
            description="In order, each with `verb` (register, set, transition or remove), "
                        "`resource`, `identifier` (not for register), and `payload` (the fields; "
                        "for transition {\"status\": ...}; not for remove)"
        )],
        dry_run: DryRun = False,
    ) -> dict[str, Any]:
        """Make several changes as one: all of them, or none.

        For entities that are only valid together, such as an independence
        group and its pairwise separations. Give an `id` to those that others
        in the list refer to.
        """
        try:
            asked = [Mutation(**mutation) for mutation in mutations]
        except TypeError:
            asked = []      # the gateway says what is wrong with them
        return self._write(lambda gateway: gateway.apply(mutations, dry_run=dry_run), asked)

    # ── Private helpers ───────────────────────────────────────────

    def _write(
        self, operation: Callable[[Gateway], GatewayResult], asked: Sequence[Mutation] = ()
    ) -> dict[str, Any]:
        """Run one operation that changes something, and reply with the IDs concerned.

        Nothing is done if that would replace what the agent has not seen. Then
        it is shown what that is, and may do the same again if it means it.

        Args:
            operation: What to do.
            asked: The same as mutations, one for each entity in the result.
        """
        def written(client: EpistemeClient) -> GatewayResult:
            unseen = self._seen.overlooked(client.gateway.graph, asked)
            result = operation(client.gateway)
            if result.status != "ok":
                return result
            if unseen:
                client.refresh()
                for (resource, identifier), present in unseen.items():
                    self._seen.note(resource, {"id": identifier, **present}, present)
                return GatewayResult(
                    "conflict", False,
                    "Nothing was saved: this would replace something you have not seen. `now` has "
                    "what is there. If your change still makes sense, make it again",
                    data={"now": {identifier: present for (_, identifier), present in unseen.items()}},
                )
            entities = (
                [item["resource"] for item in result.data["items"]] if "items" in result.data
                else [result.data["resource"]]
            )
            ids = [entity["id"] for entity in entities]
            result.data = {"ids": ids} if "items" in result.data else {"id": ids[0]}
            client.save()       # comparing with others must not make it a conflict
            if result.changed:
                for mutation, entity in zip(asked, entities):
                    self._know(mutation, entity)
            close = {
                entity["id"]: found for mutation, entity in zip(asked, entities)
                if mutation.verb == "register" and (found := similar(
                    client.gateway.graph, mutation.resource, entity, besides=frozenset(ids),
                ))
            }
            if close:
                result.data["similar"] = close if "ids" in result.data else close[ids[0]]
                result.message += (
                    ". There is something `similar`: if it says the same, remove yours and use that"
                )
            return result
        return self._session(written)

    def _know(self, mutation: Mutation, entity: dict[str, Any]) -> None:
        """Take note of what the agent has written itself."""
        if mutation.verb in ("register", "review"):
            self._seen.note(mutation.resource, entity)
        elif mutation.verb in ("set", "transition"):
            written = set(mutation.payload)
            if "adjudication_rationale" in written:     # it takes these from the evidence
                written |= {"observed", "observed_uncertainty"}
            self._seen.note(mutation.resource, entity, written)

    def _call(
        self, operation: Callable[[Gateway], GatewayResult], *, needs_project: bool = True
    ) -> dict[str, Any]:
        """Run one gateway operation."""
        return self._session(lambda client: operation(client.gateway), needs_project=needs_project)

    def _session(
        self, operation: Callable[[EpistemeClient], GatewayResult], *, needs_project: bool = True
    ) -> dict[str, Any]:
        """Open the graph, run one operation, and save.

        Without a project in the folder, nothing is read or written: an empty
        graph would look like a project with nothing in it, and a write would
        start a project that nobody asked for.
        """
        try:
            if needs_project and validate_workspace(build_context(self._workspace)):
                return _envelope(_refused(
                    f"There is no Episteme project in {self._workspace}. Ask the person you "
                    "work with whether to start one there, with: episteme init"
                ))
            for attempt in range(_ATTEMPTS):
                try:
                    with connect(
                        workspace=self._workspace,
                        agent_id=self._agent_id,
                        agent_rules=self._agent_id is not None,
                    ) as client:
                        result = operation(client)
                    break
                except SaveConflictError as exc:
                    if not exc.name_taken or attempt == _ATTEMPTS - 1:
                        raise
        except SaveConflictError as exc:
            result = GatewayResult(
                "conflict", False, f"{exc.message}. Nothing was saved", exc.findings
            )
        except (OSError, ValueError) as exc:
            result = _refused(f"Could not read or write the graph: {exc}")
        return _envelope(result)


def _refused(message: str) -> GatewayResult:
    return GatewayResult("error", False, message)


def _held(fields: dict[str, Any]) -> dict[str, Any]:
    """Leave out the fields that hold nothing."""
    return {name: value for name, value in fields.items() if value not in (None, [], {})}


_BRIEFLY = 100
"""How much of a text a short history shows."""


def _in_short(change: dict[str, Any], about: str | None) -> dict[str, Any]:
    """Tell a change in a few words.

    Of what is new, only the fields that say what it is, and long texts are cut.
    Seen from another entity (``about``), it is that entity's fields that changed.
    """
    def cut(value: Any) -> Any:
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return value if len(text) <= _BRIEFLY else text[:_BRIEFLY] + "…"

    spec = RESOURCE_SPECS.get(change.get("resource"))
    new = change["operation"].startswith("register_") and about in (None, change["id"])
    told = {
        name: [cut(old), cut(now)] for name, (old, now) in change["changes"].items()
        if not new or spec is None or name in spec.brief
    }
    return {
        **{name: value for name, value in change.items() if name != "transaction_id"},
        "changes": told,
    }


def _file_hash(workspace: Path, path: str | None) -> str | None:
    """Return a hash of a file in the workspace, to tell its versions apart."""
    if not path:
        return None
    file = (workspace / path).resolve()
    if not file.is_relative_to(workspace) or not file.is_file():
        return None
    return f"sha256:{sha256(file.read_bytes()).hexdigest()[:16]}"


_LONGEST = 100
"""How many entries of a list in the result of a query are shown."""


def _shortened(value: Any, place: str, lengths: dict[str, int]) -> Any:
    """Cut long lists in a value, noting in ``lengths`` how long they were."""
    if isinstance(value, dict):
        return {name: _shortened(part, name, lengths) for name, part in value.items()}
    if isinstance(value, list) and len(value) > _LONGEST:
        lengths[place] = len(value)
        return value[:_LONGEST]
    return value


def _part(result: GatewayResult, offset: int | None = None) -> GatewayResult:
    """Say so if there is more than what is shown, and where it goes on."""
    if result.status != "ok":
        return result
    shown, count = len(result.data["items"]), result.data["count"]
    message = result.message
    if shown < count:
        message += f". Showing {shown}"
        if offset is not None and shown and offset + shown < count:
            message += f", the next one is number {offset + shown}"
    return GatewayResult("ok", False, message, data=result.data)


_FINDINGS = 10
"""How many kinds of finding a reply shows, the worst first."""


def _envelope(result: GatewayResult) -> dict[str, Any]:
    """Turn a gateway result into what a tool returns."""
    findings = format_grouped(sorted(result.findings, key=lambda f: -f.severity.value))
    return {
        "status": result.status, "changed": result.changed, "message": result.message,
        **_held({"findings": findings[:_FINDINGS], "data": result.data}),
        **({"more_findings": len(findings) - _FINDINGS} if len(findings) > _FINDINGS else {}),
    }


__all__ = ["build_server"]
