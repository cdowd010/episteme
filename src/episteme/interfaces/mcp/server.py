"""MCP tools over the gateway.

Agents get the verbs people have, under the same invariants and lifecycle
rules, and under the stricter ones in ``controlplane/agent_rules.py``: an
agent's account of its own work should not have to be taken on trust.

Each call opens the graph, does its work, and saves. Between calls, only what
the agent has seen is remembered, so several agents and people can work on one
graph at a time without undoing what the others did.
"""
from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, Tool, ToolAnnotations
from pydantic import Field

from ... import __version__
from ...client import EpistemeClient, EpistemeClientError, SaveConflictError, connect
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
from ...views.brief import format_brief
from ...views.review import format_verdict, lay_out
from ..standing import where_it_stands, with_state

_INSTRUCTIONS = """\
Episteme keeps a research project's reasoning as a graph: hypotheses rest on \
assumptions, predictions follow from hypotheses, and observations bear on \
predictions. It checks every change and says what is missing or inconsistent. \
It does not run analyses.

- Start each session with `status`: what was found, what the project holds and \
what it has dropped, open objections, what awaits evidence, a verdict or a \
review, the problems, and what changed lately. Call `search` to find what is \
there already.
- Replies leave out what is empty: a field that is not there has no value, and \
no `findings` means there are none. Long lists come in parts, and the message \
says where to go on. `get` has all that an entry holds.
- `evidence_kind` says whether a prediction was made before anyone knew the \
outcome (novel_prediction), after (retrodiction), or from what was fitted to it \
(fit_consistency).
- `inconclusive` is the verdict when the evidence cannot tell. `stressed` is \
for real tension.\
"""

_WRITING_INSTRUCTIONS = """
- `status` begins with what concerns your own work (`for_you`). Settle that first.
- Call `describe` with the resources you are going to write, all at once, to \
learn their fields. \
Give an `id` that says what it stands for, such as "H-runoff-feeds-algae". \
Without one, it is made from the text. Never number them.
- If a reply has `similar` entries, read them. If one says the same, remove \
yours and go on with that one.
- Every write returns `findings`: what that change newly gave rise to. Treat a \
WARNING as a question to settle, not as noise. `status` is "ok", "error" (bad \
input), "BLOCKED" (it would break an invariant) or "conflict" (someone else \
changed the same thing, or you would replace what you have not seen: read what \
is there now, and then decide). Only "ok" was saved. After `apply` it can also \
be "partial": all was saved but what is in `left_out`.
- Write predictions down, and read the reply, before you start the run that \
tests them.
- Record what did not work out as readily as what did. Recording bad news \
(refuted, retracted, falsified) is never blocked by the problems it causes \
further on.
- Use `transition` for what turned out to be wrong, which keeps the history. \
`remove` is only for entries made by mistake.
- Write a prediction's `predicted` so that it can be checked: a range such as \
"< 0.03" or "between 0.1 and 0.2", "0.15 ± 0.01", or true or false. Episteme \
then says whether an outcome meets it, and refuses a verdict that it \
contradicts. Units belong in `observable`.
- A verdict takes `observed` from the evidence it cites.
- Evidence fixes things. Once an observation bears on a prediction, neither its \
value nor what the prediction claimed can be changed.
- A verdict awaits review by someone else. With `review` you can agree with \
the verdicts of others, or object to them, to hypotheses, assumptions and \
discoveries. An objection stays open until whoever raised it withdraws it, so \
answer those that concern you: `set` the `reply` of the review.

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
Offset = Annotated[int, Field(description="How many to skip", ge=0)]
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
    server = _Server(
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


class _Server(MCPServer):
    """An MCP server that fails loudly: on parameters it does not know, and when a tool refuses."""

    async def list_tools(self) -> list[Tool]:
        """List the tools, saying that they take no other parameters."""
        return [
            tool.model_copy(update={
                "input_schema": {**tool.input_schema, "additionalProperties": False}
            })
            for tool in await super().list_tools()
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        """Call a tool. Ignoring a misspelled ``dry_run`` would save what was only to be checked."""
        takes = {tool.name: tool.input_schema["properties"] for tool in await self.list_tools()}
        unknown = sorted(set(arguments) - set(takes.get(name, arguments)))
        if unknown:
            raise ToolError(
                f"{name} takes {', '.join(takes[name])}, not {', '.join(unknown)}. Nothing was done"
            )
        result = await super().call_tool(name, arguments, context)
        if isinstance(result, CallToolResult):
            result.is_error = result.structured_content["status"] not in ("ok", "partial")
        return result


class _Tools:
    """The tools. Their signatures and docstrings are what agents see."""

    def __init__(self, workspace: Path, agent_id: str | None) -> None:
        self._workspace = workspace
        self._agent_id = agent_id
        self._seen = Seen()

    # ── Reading ───────────────────────────────────────────────────

    def describe(
        self,
        resource: Annotated[Resource | list[Resource] | None, Field(
            description="Kind of entity, or several of them at once"
        )] = None,
        full: Annotated[bool, Field(
            description="Describe the fields as well that are rarely needed"
        )] = False,
    ) -> dict[str, Any]:
        """Describe a resource: its fields, allowed values, and status transitions.

        Without a resource, say what each resource and each query is for.
        """
        def described(gateway: Gateway) -> GatewayResult:
            if not isinstance(resource, list):
                return gateway.describe(resource, full=full)
            results = [gateway.describe(each, full=full) for each in resource]
            refused = next((result for result in results if result.status != "ok"), None)
            return refused or GatewayResult(
                "ok", False, f"Described {', '.join(resource)}",
                data={"described": [result.data for result in results]},
            )
        return self._call(described, needs_project=False)

    def get(self, resource: Resource, id: str) -> dict[str, Any]:
        """Get one entity by ID, with all of its fields."""
        def found(gateway: Gateway) -> GatewayResult:
            result = gateway.get(resource, id)
            if result.status == "ok":
                self._seen.note(resource, result.data["resource"])
                [item] = with_state(gateway.graph, resource, [result.data["resource"]])
                result.data = {"resource": _held(item)}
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
        section: Annotated[str | None, Field(
            description="Only what is in this section of `status`, such as \"awaiting_review\", "
                        "in the order it has there"
        )] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """List entities of one kind, in short. `get` has all there is about one."""
        def listed(gateway: Gateway) -> GatewayResult:
            result = gateway.page(resource, filters, section=section, limit=limit, offset=offset)
            if result.status != "ok":
                return result
            names = only or ["id", *RESOURCE_SPECS[resource].brief]
            known = get_entity_class(resource).__dataclass_fields__
            unknown = sorted(set(names) - set(known))
            if unknown:
                return _refused(
                    f"{resource} has no field(s) {', '.join(unknown)} (it has {', '.join(known)})"
                )
            found = result.data["items"]
            items = [{name: item[name] for name in names} for item in found]
            result.data["items"] = [
                _held(item) for item in
                (items if only else with_state(gateway.graph, resource, items))
            ]
            part = _part(result, offset)
            for item in found[:len(part.data["items"])]:
                self._seen.note(resource, item, names)
            return part
        return self._call(listed)

    def search(
        self,
        text: Annotated[str, Field(description="Words that all have to occur, in any order")],
        resource: Annotated[Resource | None, Field(description="Only this kind of entity")] = None,
        limit: Limit = 20,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Find entities by the words in them, e.g. before registering something similar."""
        def searched(gateway: Gateway) -> GatewayResult:
            return _part(gateway.search(text, resource, limit=limit, offset=offset), offset)
        return self._call(searched)

    def query(
        self,
        name: Query,
        id: Annotated[str, Field(
            description="ID of what it is about. `describe` without a resource says what kind of "
                        "entity each query takes."
        )],
        limit: Annotated[int, Field(description="At most this many of each list", ge=1)] = 100,
    ) -> dict[str, Any]:
        """Follow the graph's links, e.g. everything a prediction's refutation would affect.

        Of long lists, the first are shown, and the message says how many there
        are: a higher `limit` shows all.
        """
        def asked(gateway: Gateway) -> GatewayResult:
            spec = QUERY_SPECS.get(name)
            result = gateway.query(name, **({spec.takes: id} if spec else {}))
            if result.status != "ok":
                return result
            lengths: dict[str, int] = {}
            found = _shortened(result.data["result"], "result", limit, lengths)
            message = result.message + "".join(
                f". {place} shows {limit} of {length}" for place, length in lengths.items()
            )
            return GatewayResult("ok", False, message, data={"result": found})
        return self._call(asked)

    def evidence(
        self,
        id: Annotated[str | list[str], Field(
            description="ID of a hypothesis or a prediction, or several of them at once"
        )],
    ) -> dict[str, Any]:
        """Show what a hypothesis or a verdict rests on.

        Of a prediction, all it takes to review the verdict: the claim, what
        was observed and by whom, the reason given, the hypotheses it follows
        from, what is taken on trust, and other reviews.

        Of a hypothesis, how it stands: `own` has the predictions made from it,
        and `inherited` those of hypotheses that depend on it. `fitted`
        predictions agree with data they were tuned to, so do not count them as
        tests that were passed. Only the groups in `independent_lines` are
        independent of each other.
        """
        def shown(gateway: Gateway) -> GatewayResult:
            if not isinstance(id, list):
                return _basis(gateway, id)
            gateway.graph.expect((kind, each) for each in id for kind in ("hypothesis", "prediction"))
            results = [_basis(gateway, each) for each in id]
            refused = [result.message for result in results if result.status != "ok"]
            if refused:
                return _refused("; ".join(refused))
            sheets = [result.data for result in results]
            fit = _fitting(sheets)
            message = f"Showed the evidence on {', '.join(id[:fit])}"
            if id[fit:]:
                message += f". No room for more: ask for {', '.join(id[fit:])} next"
            return GatewayResult("ok", False, message, data={"items": sheets[:fit]})
        return self._call(shown)

    def status(
        self,
        since: Annotated[str | None, Field(
            description="Tell what changed from this date (YYYY-MM-DD) or time on. By default, "
                        "the few latest changes, and `for_you` all since your own last change"
        )] = None,
    ) -> dict[str, Any]:
        """Say where the project stands. Call it first in every session.

        First, `for_you`: objections to your work, replies to yours, and what
        others did to what you have worked on. Then what was found, the aims,
        the hypotheses with their evidence, those that were dropped and why,
        open objections, predictions awaiting evidence or a verdict, verdicts
        awaiting review, problems, dead ends, and recent changes. Each section
        shows the first few, and `more_...` says how many more there are:
        `list` with that `section` has all. A `source` says whose claim
        something is.
        """
        def summarized(client: EpistemeClient) -> GatewayResult:
            summary = where_it_stands(client, since)
            return GatewayResult("ok", False, summary.headline, data=format_brief(summary))
        return self._session(summarized)

    def validate(
        self,
        min_severity: Literal["INFO", "WARNING", "CRITICAL"] = "INFO",
        id: Annotated[str | None, Field(description="Only findings about this entity")] = None,
        limit: Limit = 30,
        offset: Offset = 0,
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
            shown = grouped[offset:offset + limit]
            shown = shown[:_fitting(shown)]
            message = f"Project is {report.overall}"
            if len(shown) < len(grouped):
                message += f". Showing {len(shown)} of {len(grouped)} kinds of finding"
                message += _going_on(offset, len(shown), len(grouped))
            return GatewayResult(
                "ok", False, message, data={**format_health_dict(report), "findings": shown}
            )
        return self._session(validated)

    def history(
        self,
        id: Annotated[str | None, Field(description="Only what happened to this entity")] = None,
        agent_id: Annotated[str | None, Field(description="Only changes by this agent")] = None,
        since: Annotated[str | None, Field(
            description="Only from this date (YYYY-MM-DD) or time on"
        )] = None,
        limit: Limit = 20,
        offset: Offset = 0,
        full: Annotated[bool, Field(description="Every field, and long texts whole")] = False,
    ) -> dict[str, Any]:
        """Show what was changed, when, and by whom, latest first, with old and new values."""
        def told(gateway: Gateway) -> GatewayResult:
            result = gateway.history(
                id, agent_id=agent_id, since=since, limit=limit, offset=offset
            )
            if result.status != "ok" or full:
                return _part(result, offset)
            items = [_in_short(item, id) for item in result.data["items"]]
            shortened = items != result.data["items"]
            result.data["items"] = items
            part = _part(result, offset)
            if shortened:
                part.message += ". Shortened: `full` shows everything"
            return part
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
            lambda gateway: gateway.register(resource, fields, dry_run=dry_run), registers=resource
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
        run = _held({
            "description": description, "predictions": predictions,
            "observation_id": observation_id, "observation": observation,
            "observations": observations, "git_sha": git_sha, "result_date": result_date,
        })
        return self._write(lambda gateway: gateway.apply([
            Mutation("record_run", "analysis", analysis_id, {"result": result, **run}),
        ], dry_run=dry_run))

    def set_fields(
        self, resource: Resource, id: str, fields: Fields, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Change fields of an entity. Fields left out stay as they are; null clears one.

        To adjudicate a prediction, set `status`, `observed`,
        `observed_uncertainty` and `adjudication_rationale` in one call. The
        rationale is {"text": why, "evidence_refs": [observation IDs]}. Cite
        all of the evidence, including what speaks against your decision.
        """
        return self._write(lambda gateway: gateway.set(resource, id, fields, dry_run=dry_run))

    def review(
        self,
        id: Annotated[str, Field(
            description="ID of a decided prediction, or of a hypothesis, assumption or discovery "
                        "you object to"
        )],
        agrees: Annotated[bool, Field(
            description="Whether you agree. Only a verdict can be agreed with."
        )],
        note: Annotated[str, Field(
            description="Why, having looked at the claim, the outcome and the evidence"
        )],
        found: Annotated[Any, Field(
            description="If you checked it yourself, e.g. by running it again: the value you got, "
                        "to compare with `observed`"
        )] = None,
        dry_run: DryRun = False,
    ) -> dict[str, Any]:
        """Say whether you agree with someone else's verdict, or object to something else.

        Not for verdicts you made or whose evidence you recorded. Look at what
        it rests on with `evidence` first. Both can be done for several at
        once: `evidence` takes a list, and `apply` the verb `review`. If
        something is wrong with it, object, even if the verdict may hold: a
        doubt in the note of an agreement is easily overlooked. An objection
        stays open until you withdraw it (`transition` the review to
        "withdrawn"), or what it is about changes. To answer one that concerns
        you, `set` the review's `reply`.
        """
        return self._write(
            lambda gateway: gateway.review(id, agrees, note, found=found, dry_run=dry_run)
        )

    def transition(
        self, resource: Resource, id: str, status: str, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Move an entity to a new status. `describe` lists the transitions allowed."""
        return self._write(
            lambda gateway: gateway.transition(resource, id, status, dry_run=dry_run)
        )

    def remove(self, resource: Resource, id: str, dry_run: DryRun = False) -> dict[str, Any]:
        """Remove an entity that was entered by mistake.

        For something that turned out to be wrong, use `transition`.
        """
        return self._write(lambda gateway: gateway.remove(resource, id, dry_run=dry_run))

    def apply(
        self,
        mutations: Annotated[list[dict[str, Any]], Field(
            description="In order, each with a `verb` (register, set, transition, remove, review "
                        "or record_run) and what the tool of that name takes, e.g. "
                        "{\"verb\": \"set\", \"resource\": \"hypothesis\", \"id\": \"H-runoff\", "
                        "\"fields\": {...}}"
        )],
        together: Annotated[bool, Field(
            description="All or none: save nothing if any of them is refused"
        )] = False,
        dry_run: DryRun = False,
    ) -> dict[str, Any]:
        """Make several changes in one call. What is sound is saved.

        What is refused is in `left_out`, with everything that rests on it and
        `why`. Put those right and send only them again. Later changes can
        refer to earlier ones: give an `id` to what others name.
        """
        return self._write(
            lambda gateway: gateway.apply(mutations, together=together, dry_run=dry_run)
        )

    # ── Private helpers ───────────────────────────────────────────

    def _write(
        self, operation: Callable[[Gateway], GatewayResult], *, registers: str | None = None
    ) -> dict[str, Any]:
        """Run one operation that changes something, and reply with the IDs concerned.

        Args:
            operation: What to do.
            registers: The kind of entity that it registers, if it does only that.
        """
        def written(client: EpistemeClient) -> GatewayResult:
            result = operation(client.gateway)
            if result.status not in ("ok", "partial"):
                return result
            client.save()       # comparing with others must not make it a conflict
            several = "items" in result.data
            made = result.data["items"] if several else [{
                "verb": "register" if registers else "", "resource_type": registers,
                "resource": result.data["resource"],
            }]
            ids = [item["resource"]["id"] for item in made]
            close = {
                item["resource"]["id"]: found for item in made
                if item["verb"] == "register" and (found := similar(
                    client.gateway.graph, item["resource_type"], item["resource"],
                    besides=frozenset(ids),
                ))
            }
            result.data = {
                **({"ids": ids} if several else {"id": ids[0]}),
                **({"left_out": result.data["left_out"]} if "left_out" in result.data else {}),
            }
            if close:
                result.data["similar"] = close if several else close[ids[0]]
                result.message += (
                    ". There is something `similar`: if it says the same, remove yours and use that"
                )
            return result
        return self._session(written)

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
                        seen=self._seen,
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
        except EpistemeClientError as exc:
            result = GatewayResult(exc.status, False, exc.message, exc.findings)
        except (OSError, ValueError) as exc:
            result = _refused(f"Could not read or write the graph: {exc}")
        return _envelope(result)


def _refused(message: str) -> GatewayResult:
    return GatewayResult("error", False, message)


def _held(fields: dict[str, Any]) -> dict[str, Any]:
    """Leave out the fields that hold nothing."""
    return {name: value for name, value in fields.items() if value not in (None, [], {})}


def _basis(gateway: Gateway, identifier: str) -> GatewayResult:
    """Show what a hypothesis or the verdict on a prediction rests on."""
    graph = gateway.graph
    if identifier in graph.hypotheses:
        summary = evidence_summary(graph, HypothesisId(identifier))
        said, data = describe_evidence(summary), serialize_value(summary)
    elif identifier in graph.predictions:
        verdict = lay_out(graph, graph.predictions[identifier])
        said, data = f"{identifier} is {verdict.status}", format_verdict(verdict)
    else:
        return _refused(f"There is no hypothesis or prediction {identifier!r}")
    return GatewayResult("ok", False, said, data=_held({
        name: _held(part) if isinstance(part, dict)
        else [_held(item) if isinstance(item, dict) else item for item in part]
        if isinstance(part, list) else part
        for name, part in data.items()
    }))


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


def _shortened(value: Any, place: str, longest: int, lengths: dict[str, int]) -> Any:
    """Cut long lists in a value, noting in ``lengths`` how long they were."""
    if isinstance(value, dict):
        return {name: _shortened(part, name, longest, lengths) for name, part in value.items()}
    if isinstance(value, list) and len(value) > longest:
        lengths[place] = len(value)
        return value[:longest]
    return value


_LONGEST = 40_000
"""How many characters of a list to show in one reply. Clients cut what is much longer."""


def _fitting(items: list[Any]) -> int:
    """Count how many of the first items fit in one reply. One always does, whole."""
    length = 0
    for number, item in enumerate(items):
        length += len(json.dumps(item, ensure_ascii=False))
        if number and length > _LONGEST:
            return number
    return len(items)


def _part(result: GatewayResult, offset: int) -> GatewayResult:
    """Show as many items as fit in one reply, and say so if there are more."""
    if result.status != "ok":
        return result
    items, count = result.data["items"], result.data["count"]
    shown = items[:_fitting(items)]
    message = result.message
    if len(shown) < count:
        message += f". Showing {len(shown)}" + _going_on(offset, len(shown), count)
    return GatewayResult("ok", False, message, data={**result.data, "items": shown})


def _going_on(offset: int, shown: int, count: int) -> str:
    """Say how to get what comes after the part of a list that is shown, if anything does."""
    after = offset + shown
    return f". For the next ones, set `offset` to {after}" if shown and after < count else ""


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
