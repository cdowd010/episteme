"""MCP tools over the gateway.

Agents get the verbs people have, under the same invariants and lifecycle
rules. Two things are arranged differently, because an agent's account of its
own work should not have to be taken on trust:

- Running an analysis can only be recorded together with what was observed
  (``record_run``). There is no way to log a run and leave its outcome out.
- Who recorded or adjudicated something is filled in from the server's
  configuration, not by the agent.

Each call opens the graph, does its work, and saves. Nothing is held between
calls, so several agents and people can work on one graph at a time.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from ... import __version__
from ...client import EpistemeClient, SaveConflictError, connect
from ...controlplane.gateway import QUERY_SPECS, RESOURCE_SPECS, Gateway, GatewayResult
from ...epistemic.codec import get_entity_class, serialize_value
from ...epistemic.types import HypothesisId, Severity
from ...views.evidence import evidence_summary
from ...views.health import format_findings, format_health_dict, summarize_findings
from ...views.status import format_status_dict, get_status

_INSTRUCTIONS = """\
Episteme keeps a research project's reasoning as a graph: hypotheses rest on \
assumptions, predictions follow from hypotheses, and observations bear on \
predictions. It checks every change and says what is missing or inconsistent. \
It does not run analyses.

- Call `status` and `validate` to see where a project stands.
- Call `describe` with a resource before writing one, to learn its fields.
- Every write returns `findings`: what that change newly gave rise to. Treat a \
WARNING as a question to settle, not as noise. `status` is "ok", "error" (bad \
input), "BLOCKED" (it would break an invariant) or "conflict" (someone else \
changed the same thing: read it again). Only "ok" was saved.
- Record what did not work out as readily as what did. Recording bad news \
(refuted, retracted, falsified) is never blocked by the problems it causes \
further on.
- Use `transition` for what turned out to be wrong, which keeps the history. \
`remove` is only for entries made by mistake.\
"""

_WRITING_INSTRUCTIONS = """

When you are stuck on a CRITICAL finding, choose one: retract the hypothesis, \
register a dead_end saying what was tried and why it failed, register a \
replacement with `supersedes`, or leave it as it is and raise it with a person.\
"""

_READ_ONLY_INSTRUCTIONS = """

This server is read-only: your part is to review. Look for stale analyses, \
predictions adjudicated by whoever recorded the evidence, and conclusions that \
rest on untested assumptions. Report what you find to whoever can act on it.\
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
DryRun = Annotated[bool, Field(description="Check the change and report, without making it")]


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
        read_only: Leave out every tool that writes.

    Returns:
        MCPServer: The server, ready to ``run``.
    """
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
        evidence=tools.evidence, status=tools.status, validate=tools.validate,
    )
    if not read_only:
        offer(_ADDS, register=tools.register, record_run=tools.record_run)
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

    # ── Reading ───────────────────────────────────────────────────

    def describe(self, resource: Resource | None = None) -> dict[str, Any]:
        """Describe a resource: its fields, allowed values, and status transitions.

        Without a resource, list the resources and the available queries.
        """
        return self._call(lambda gateway: gateway.describe(resource))

    def get(self, resource: Resource, id: str) -> dict[str, Any]:
        """Get one entity by ID."""
        return self._call(lambda gateway: gateway.get(resource, id))

    def list_entities(
        self,
        resource: Resource,
        filters: Annotated[dict[str, Any], Field(
            description="Field values to match, e.g. {\"status\": \"pending\"}. "
                        "For list fields: values it must contain."
        )] = {},  # noqa: B006 (never mutated)
        only: Annotated[list[str], Field(
            description="Fields to return, e.g. [\"id\", \"statement\"]. All when empty."
        )] = [],  # noqa: B006
    ) -> dict[str, Any]:
        """List entities of one kind. Name the fields you need in `only` to keep it short."""
        def listed(gateway: Gateway) -> GatewayResult:
            result = gateway.list(resource, **filters)
            if result.status != "ok" or not only:
                return result
            unknown = sorted(set(only) - set(get_entity_class(resource).__dataclass_fields__))
            if unknown:
                return _refused(f"{resource} has no field(s) {', '.join(unknown)}")
            items = [{name: item[name] for name in only} for item in result.data["items"]]
            result.data = {**result.data, "items": items}
            return result
        return self._call(listed)

    def query(
        self,
        name: Query,
        params: Annotated[dict[str, str], Field(
            description="IDs the query takes. `describe` without a resource lists them."
        )],
    ) -> dict[str, Any]:
        """Follow the graph's links, e.g. everything a prediction's refutation would affect."""
        return self._call(lambda gateway: gateway.query(name, **params))

    def evidence(self, hypothesis_id: str) -> dict[str, Any]:
        """Show how a hypothesis stands: predictions, observations, assumptions, analyses."""
        def summarized(gateway: Gateway) -> GatewayResult:
            found = gateway.get("hypothesis", hypothesis_id)
            if found.status != "ok":
                return found
            summary = evidence_summary(gateway.graph, HypothesisId(hypothesis_id))
            return GatewayResult(
                "ok", False, f"Evidence for hypothesis {hypothesis_id!r}",
                data=serialize_value(summary),
            )
        return self._call(summarized)

    def status(self) -> dict[str, Any]:
        """Summarize the project: counts, prediction outcomes, and gaps in the evidence."""
        def summarized(client: EpistemeClient) -> GatewayResult:
            summary = get_status(
                client.gateway.graph,
                project_name=self._workspace.name,
                location=str(self._workspace),
                health_summary=summarize_findings(client.validate()).overall,
            )
            return GatewayResult(
                "ok", False, f"Project is {summary.health_summary}",
                data=format_status_dict(summary),
            )
        return self._session(summarized)

    def validate(
        self, min_severity: Literal["INFO", "WARNING", "CRITICAL"] = "INFO"
    ) -> dict[str, Any]:
        """Run every check on the graph. Reports all open findings, not only recent ones."""
        def validated(client: EpistemeClient) -> GatewayResult:
            report = summarize_findings(client.validate())
            data = format_health_dict(report)
            data["findings"] = format_findings(
                f for f in report.findings if f.severity.value >= Severity[min_severity].value
            )
            return GatewayResult("ok", False, f"Project is {report.overall}", data=data)
        return self._session(validated)

    # ── Writing ───────────────────────────────────────────────────

    def register(
        self, resource: Resource, fields: Fields, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Register a new entity. `fields` must include `id`.

        For what came out of an analysis you ran, use `record_run`.
        """
        return self._call(
            lambda gateway: gateway.register(resource, fields, dry_run=dry_run),
            written=[{"verb": "register", "resource": resource, "payload": fields}],
        )

    def record_run(
        self,
        analysis_id: Annotated[str, Field(description="ID of the registered analysis you ran")],
        result: Annotated[Any, Field(description="What it returned, whether expected or not")],
        observation_id: Annotated[str, Field(description="ID for the new observation")],
        description: Annotated[str, Field(description="What was observed, in words")],
        predictions: Annotated[list[str], Field(
            description="IDs of the predictions it bears on, for or against"
        )] = [],  # noqa: B006
        observation: Annotated[dict[str, Any], Field(
            description="Further observation fields, such as `uncertainty`, `methodology`, "
                        "`experiment`. `value` defaults to the result."
        )] = {},  # noqa: B006
        git_sha: Annotated[str | None, Field(description="Commit of the analysis code")] = None,
        result_date: Annotated[str | None, Field(
            description="When it ran (YYYY-MM-DD). Defaults to today."
        )] = None,
        dry_run: DryRun = False,
    ) -> dict[str, Any]:
        """Record that you ran an analysis, and what you observed. Do this for every run.

        Stores the result on the analysis and registers a preliminary
        observation, both or neither.
        """
        if "status" in observation:
            return _envelope(_refused(
                "An observation from a run starts out as preliminary. Leave out 'status'"
            ))
        fields = {
            "id": observation_id, "description": description, "predictions": predictions,
            **observation,
        }
        return self._call(
            lambda gateway: gateway.record_run(
                analysis_id, result, fields,
                git_sha=git_sha, result_date=result_date, dry_run=dry_run,
            ),
            written=[{"verb": "register", "resource": "observation", "payload": fields}],
        )

    def set_fields(
        self, resource: Resource, id: str, fields: Fields, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Change fields of an entity. Fields left out stay as they are; null clears one.

        To adjudicate a prediction, set `status`, `observed` and
        `adjudication_rationale` in one call.
        """
        return self._call(
            lambda gateway: gateway.set(resource, id, fields, dry_run=dry_run),
            written=[{"verb": "set", "resource": resource, "payload": fields}],
        )

    def transition(
        self, resource: Resource, id: str, status: str, dry_run: DryRun = False
    ) -> dict[str, Any]:
        """Move an entity to a new status. `describe` lists the transitions allowed."""
        return self._call(
            lambda gateway: gateway.transition(resource, id, status, dry_run=dry_run)
        )

    def remove(self, resource: Resource, id: str, dry_run: DryRun = False) -> dict[str, Any]:
        """Remove an entity that was entered by mistake.

        For something that turned out to be wrong, use `transition`.
        """
        return self._call(lambda gateway: gateway.remove(resource, id, dry_run=dry_run))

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
        group and its pairwise separations.
        """
        return self._call(
            lambda gateway: gateway.apply(mutations, dry_run=dry_run), written=mutations
        )

    # ── Private helpers ───────────────────────────────────────────

    def _call(
        self,
        operation: Callable[[Gateway], GatewayResult],
        *,
        written: Iterable[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        """Run one gateway operation, unless it writes what agents may not."""
        for mutation in written:
            objection = _objection(mutation)
            if objection:
                return _envelope(_refused(objection))
        return self._session(lambda client: operation(client.gateway))

    def _session(
        self, operation: Callable[[EpistemeClient], GatewayResult]
    ) -> dict[str, Any]:
        """Open the graph, run one operation, and save."""
        try:
            with connect(workspace=self._workspace, agent_id=self._agent_id) as client:
                result = operation(client)
        except SaveConflictError as exc:
            result = GatewayResult(
                "conflict", False, f"{exc.message}. Nothing was saved", exc.findings
            )
        except (OSError, ValueError) as exc:
            result = _refused(f"Could not read or write the graph: {exc}")
        return _envelope(result)


def _objection(mutation: Mapping[str, Any]) -> str | None:
    """Say why an agent may not write this, or ``None`` if it may."""
    resource, payload = mutation.get("resource"), mutation.get("payload")
    if mutation.get("verb") == "record_result":
        return "Use record_run, which records the result together with the observation"
    if resource not in RESOURCE_SPECS or not isinstance(payload, Mapping):
        return None    # the gateway says what is wrong
    if resource == "analysis" and any(name.startswith("last_result") for name in payload):
        return "Use record_run to record a result, together with the observation it gave"
    *parents, leaf = RESOURCE_SPECS[resource].author_path or ("",)
    for name in parents:
        payload = payload.get(name)
        if not isinstance(payload, Mapping):
            return None
    if leaf in payload:
        return f"Leave out {leaf!r}: it is filled in from the server's --agent-id"
    return None


def _refused(message: str) -> GatewayResult:
    return GatewayResult("error", False, message)


def _envelope(result: GatewayResult) -> dict[str, Any]:
    """Turn a gateway result into what a tool returns."""
    return {
        "status": result.status,
        "changed": result.changed,
        "message": result.message,
        "findings": format_findings(result.findings),
        "transaction_id": result.transaction_id,
        "data": result.data,
    }


__all__ = ["build_server"]
