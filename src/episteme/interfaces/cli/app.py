"""The ``episteme`` command and its subcommands.

Commands look at the research record, and look after the files it is kept in.
Recording research is done through the Python API or the MCP server. The one
exception is accepting a finding, which only a person may do.

Exit codes: 0 when all is well, 1 when there are CRITICAL findings (or, for
``prose --check``, blocks out of date), 2 when the command could not do its work.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import click
from rich.cells import cell_len
from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from ... import __version__
from ...adapters import CsvExporter, DirectorySink, JsonExporter, MarkdownProseSync
from ...client import EpistemeClient, EpistemeClientError, Workspace, connect
from ...config import build_context, prose_files, validate_workspace
from ...controlplane.export import export as export_graph
from ...controlplane.gateway import RESOURCE_SPECS, GatewayResult
from ...controlplane.prose import sync_prose, verify_prose_sync
from ...controlplane.render import render_all
from ...controlplane.validate import ProjectValidator
from ...epistemic.codec import reference_fields, serialize_value
from ...epistemic.criteria import describe_predicted
from ...epistemic.overview import overview_of
from ...epistemic.ports import EpistemicGraphPort
from ...epistemic.types import Finding
from ...views.brief import Brief, Line, format_brief, local_time
from ...views.evidence import describe_evidence, evidence_summary
from ...views.health import (
    HealthReport,
    format_findings,
    format_health_dict,
    group_findings,
    summarize_findings,
)
from ...views.markdown import MarkdownRenderer, render_block
from ...views.review import Verdict, format_verdict, review_queue
from ...views.status import format_status_dict, get_status
from ..standing import where_it_stands, with_state

_STYLES = {
    "CRITICAL": "bold red",
    "WARNING": "yellow",
    "WARNINGS": "yellow",
    "INFO": "dim",
    "HEALTHY": "green",
}


class _CannotRun(click.ClickException):
    """The command could not do its work. Not a statement about the graph."""

    exit_code = 2


def _common_options(command: Callable) -> Callable:
    """Add the options every command takes."""
    command = click.option(
        "--json", "as_json", is_flag=True, help="Print JSON instead of text."
    )(command)
    return click.option(
        "--workspace", "-w",
        type=click.Path(exists=True, file_okay=False, path_type=Path),
        default=".",
        help="Folder holding the project. Defaults to the current one.",
    )(command)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="episteme")
def cli() -> None:
    """Inspect and audit a research graph, and write documents from it.

    Exit codes: 0 when all is well, 1 when there are CRITICAL findings or
    'prose --check' finds a block out of date, 2 when the command could not run.
    """


# ── Setting up ───────────────────────────────────────────────────


@cli.command()
@click.argument("directory", type=click.Path(file_okay=False, path_type=Path), default=".")
@click.option("--claude", is_flag=True,
              help="Also let Claude Code work on the project, through .mcp.json.")
def init(directory: Path, claude: bool) -> None:
    """Set up a project in DIRECTORY, or in the current one.

    Creates the settings file, the folder for the record, and what git needs to
    know about it. What is there already stays as it is.
    """
    directory.mkdir(parents=True, exist_ok=True)
    with _files(directory) as stored:
        created = stored.create()
    if claude:
        created += _offer_to_claude(directory)
    here = directory.resolve()
    for path in created:
        click.echo(f"Created {path.relative_to(here) if path.is_relative_to(here) else path}")
    if not created:
        click.echo("Everything is set up already")
        return
    if claude:
        click.echo(
            "Claude Code will ask to use the episteme server the next time it starts here"
        )
        if not shutil.which("uvx") and find_spec("mcp") is None:
            click.echo('The server is not installed yet: pip install "episteme-research[mcp]"')
        if directory / ".mcp.json" in created and Path(_mcp_command()).is_absolute():
            click.echo(
                "It starts the installation in this environment, by its full path. If you share "
                ".mcp.json, others need uv: install it, delete the file, and run this again"
            )
    click.echo("Next: write down a first hypothesis, in Python or through an agent. "
               "'episteme status' then says where things stand")


def _mcp_command() -> str:
    """Return how to start the MCP server from anywhere.

    An environment that is active here is not where Claude Code is started, so
    what is only found in it goes by its full path.
    """
    if shutil.which("uvx"):
        return "episteme-mcp"
    scripts = Path(sys.executable).parent
    elsewhere = os.pathsep.join(
        folder for folder in os.environ.get("PATH", "").split(os.pathsep)
        if folder and Path(folder).resolve() != scripts.resolve()
    )
    if shutil.which("episteme-mcp", path=elsewhere):
        return "episteme-mcp"
    return shutil.which("episteme-mcp", path=str(scripts)) or "episteme-mcp"


def _offer_to_claude(directory: Path) -> list[Path]:
    """Add the MCP server to the project's .mcp.json, for Claude Code.

    Through uvx where it is installed, so that the file works for everyone
    who clones the project, whatever storage the settings name by then. A
    server set up there already stays as it is.

    Returns:
        list[Path]: The file, if it was written.
    """
    path = directory / ".mcp.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except json.JSONDecodeError as exc:
        raise _CannotRun(f"{path} is not valid JSON, so it was left as it is: {exc}") from exc
    servers = config.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise _CannotRun(f"'mcpServers' in {path} is not a mapping, so it was left as it is")
    if "episteme" in servers:
        return []
    server = [_mcp_command(), "--agent-id", "claude"]
    if shutil.which("uvx"):
        server = ["uvx", "--from", "episteme-research[mcp,postgres]", *server]
    servers["episteme"] = {"command": server[0], "args": server[1:]}
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return [path]


# ── Inspection ───────────────────────────────────────────────────


@cli.command()
@_common_options
def health(workspace: Path, as_json: bool) -> None:
    """Give the overall verdict, and what is CRITICAL."""
    with _session(workspace) as client:
        report = summarize_findings(client.validate(include_accepted=True))
    if as_json:
        _print_json(format_health_dict(report))
    else:
        console = _console()
        _print_verdict(console, report)
        _print_findings(console, report.findings[:report.critical_count])
    _exit_for(report)


@cli.command()
@_common_options
def validate(workspace: Path, as_json: bool) -> None:
    """Run every check and list all findings."""
    with _session(workspace) as client:
        report = summarize_findings(client.validate(include_accepted=True, thorough=True))
        waiting = overview_of(client.gateway.graph).count("awaiting_review")
    if as_json:
        _print_json(format_health_dict(report))
    else:
        console = _console()
        _print_findings(console, report.findings)
        _print_verdict(console, report)
        if waiting:
            console.print(Text(
                f"{waiting} verdict(s) await review: 'episteme review' goes through them", "dim"
            ))
    _exit_for(report)


@cli.command()
@click.option("--counts", is_flag=True, help="How many of each kind of entity there are instead.")
@click.option("--since", metavar="WHEN", help="Show what changed since this date or time.")
@click.option(
    "--by", "agent_id", envvar="EPISTEME_AGENT_ID", metavar="NAME",
    help="Who you are, to see first what concerns your own work. Also read from "
         "EPISTEME_AGENT_ID, or from git.",
)
@_common_options
def status(
    counts: bool, since: str | None, agent_id: str | None, workspace: Path, as_json: bool
) -> None:
    """Say where the project stands, and what is waiting to be done."""
    with _session(workspace, agent_id or _git_name(workspace)) as client:
        if counts:
            summary = format_status_dict(get_status(
                client.gateway.graph,
                project_name=workspace.resolve().name,
                location=str(workspace.resolve()),
                health_summary=summarize_findings(client.validate(include_accepted=True)).overall,
            ))
        else:
            found = where_it_stands(client, since)
    if as_json:
        _print_json(summary if counts else format_brief(found))
    elif counts:
        _print_status(_console(), summary)
    else:
        _print_brief(_console(), workspace.resolve().name, found)


_KINDS = {
    **{resource: resource for resource in RESOURCE_SPECS},
    **{spec.collection_attr: resource for resource, spec in RESOURCE_SPECS.items()},
}


def _kind(context: click.Context, parameter: click.Parameter, value: str | None) -> str | None:
    """Accept a kind of entity in the singular or plural, with '-' or '_'."""
    if value is None:
        return None
    try:
        return _KINDS[value.lower().replace("-", "_")]
    except KeyError:
        known = ", ".join(spec.collection_attr for spec in RESOURCE_SPECS.values())
        raise click.BadParameter(f"{value!r} is not one of {known}") from None


@cli.command("list")
@click.argument("resource", metavar="KIND", callback=_kind)
@click.option("--status", help="Only those with this status.")
@_common_options
def list_(resource: str, status: str | None, workspace: Path, as_json: bool) -> None:
    """List what is recorded of one KIND, such as hypotheses or dead-ends."""
    with _session(workspace) as client:
        found = _require(client.gateway.list(resource, **({"status": status} if status else {})))
        found["items"] = with_state(client.gateway.graph, resource, found["items"])
    if as_json:
        _print_json(found)
        return
    _print_found([_in_brief(resource, item) for item in found["items"]])


@cli.command()
@click.argument("words", nargs=-1, required=True)
@click.option("--kind", "resource", metavar="KIND", callback=_kind,
              help="Only one kind of entity, such as hypotheses.")
@_common_options
def search(words: tuple[str, ...], resource: str | None, workspace: Path, as_json: bool) -> None:
    """Find entities that contain all of WORDS."""
    with _session(workspace) as client:
        found = _require(client.gateway.search(" ".join(words), resource))
    if as_json:
        _print_json(found)
        return
    _print_found([
        Line(item["id"], _shown(item["text"]), ", ".join(filter(None, (
            item["resource"].replace("_", " "), item.get("status"),
            f"found in its {item['field'].replace('_', ' ')}",
        ))))
        for item in found["items"]
    ])


@cli.command()
@click.argument("identifier", metavar="ID")
@_common_options
def show(identifier: str, workspace: Path, as_json: bool) -> None:
    """Show everything about the entity ID: its fields, links, and findings."""
    with _session(workspace) as client:
        graph = client.gateway.graph
        found = [
            resource for resource, spec in RESOURCE_SPECS.items()
            if identifier in getattr(graph, spec.collection_attr)
        ]
        if not found:
            raise ValueError(f"There is nothing with the ID {identifier!r}")
        findings = client.validate(include_accepted=True)
        shown = []
        for resource in found:
            source = f"{RESOURCE_SPECS[resource].collection_attr}/{identifier}"
            shown.append({
                "resource": resource,
                "fields": with_state(
                    graph, resource, [_require(client.gateway.get(resource, identifier))["resource"]]
                )[0],
                "findings": [f for f in findings if f.source == source],
                "evidence": evidence_summary(graph, identifier)
                if resource == "hypothesis" else None,
            })
        if not as_json:
            for number, item in enumerate(shown):
                if number:
                    click.echo()
                _print_entity(_console(), graph, item)
    if as_json:
        _print_json({"items": [
            {**item, "findings": format_findings(item["findings"]),
             "evidence": serialize_value(item["evidence"])}
            for item in shown
        ]})


# ── Findings that are all right as they are ──────────────────────


_by = click.option(
    "--by", "agent_id", envvar="EPISTEME_AGENT_ID", metavar="NAME",
    help="Who is doing this, for the log. Also read from EPISTEME_AGENT_ID.",
)


@cli.command()
@click.argument("identifiers", metavar="[ID]...", nargs=-1)
@click.option("--agree", "verdict", flag_value="agree",
              help="Agree with the verdicts on these predictions.")
@click.option("--disagree", "verdict", flag_value="disagree",
              help="Object to the verdicts on these predictions, or to these hypotheses "
                   "or assumptions.")
@click.option("--reply", help="Answer the reviews with these IDs. An objection stays open.")
@click.option("--withdraw", "verdict", flag_value="withdraw",
              help="Take back the reviews with these IDs, which closes objections.")
@click.option("--note", help="Why. Required to disagree.")
@click.option("--found", metavar="VALUE",
              help="What you got when you checked it yourself, to compare with what was observed.")
@click.option("--all", "everything", is_flag=True,
              help="Every verdict without a review, also those without a name on them.")
@_by
@_common_options
def review(
    identifiers: tuple[str, ...], verdict: str | None, reply: str | None, note: str | None,
    found: str | None, everything: bool, agent_id: str | None, workspace: Path, as_json: bool,
) -> None:
    """Look at verdicts someone else made, and say whether you agree.

    Without IDs, go through the verdicts that await review one at a time, or
    list them when not run at a terminal. With IDs and --agree or --disagree,
    record that for each of them. You can also object to a hypothesis, an
    assumption or a discovery. Your name comes from --by, from EPISTEME_AGENT_ID, or from
    git's user.name.

    An objection stays open until it is withdrawn, or what it is about gives
    way. 'episteme list reviews' shows them all.
    """
    name = agent_id or _git_name(workspace)
    notes: dict[str, str] = {}
    with _session(workspace, name) as client:
        if identifiers and (reply or verdict == "withdraw"):
            fields = {"reply": reply} if reply else {}
            if verdict == "withdraw":
                fields["status"] = "withdrawn"
            _require(client.gateway.apply([
                {"verb": "set", "resource": "review", "identifier": identifier, "payload": fields}
                for identifier in identifiers
            ]))
            done = "Withdrew" if verdict == "withdraw" else "Replied to"
            if as_json:
                _print_json({done.lower().replace(" ", "_"): list(identifiers)})
            else:
                click.echo(f"{done} {', '.join(identifiers)}")
            return
        if identifiers:
            if verdict is None:
                raise _CannotRun("Say --agree or --disagree")
            decided = {identifier: verdict == "agree" for identifier in identifiers}
        else:
            graph = client.gateway.graph
            queue = review_queue(graph, everything=everything, reviewer=name)
            if as_json:
                _print_json({"items": [format_verdict(item) for item in queue]})
                return
            own = len(review_queue(graph, everything=everything)) - len(queue)
            decided, notes = _go_through(queue, own)
            if not decided:
                return
        if found is not None and len(decided) > 1:
            raise _CannotRun("--found goes with a single ID")
        if len(decided) == 1:
            [(identifier, agrees)] = decided.items()
            _require(client.gateway.review(
                identifier, agrees, notes.get(identifier, note), found=_read_value(found),
            ))
        else:
            _require(client.gateway.apply([
                {"verb": "review", "resource": client.gateway.reviewable(identifier),
                 "identifier": identifier,
                 "payload": {"agrees": agrees, "note": notes.get(identifier, note)}}
                for identifier, agrees in decided.items()
            ]))
    if as_json:
        _print_json({"agreed": [i for i, a in decided.items() if a],
                     "disagreed": [i for i, a in decided.items() if not a]})
        return
    for agrees in (True, False):
        chosen = [identifier for identifier, a in decided.items() if a == agrees]
        if chosen:
            click.echo(f"{'Agreed with' if agrees else 'Objected to'} {', '.join(chosen)}")


def _go_through(queue: list[Verdict], own: int) -> tuple[dict[str, bool], dict[str, str]]:
    """Show each verdict and ask what the reviewer makes of it.

    ``own`` counts the verdicts left out because the reviewer took part in them.
    """
    console = _console()
    if own:
        console.print(Text(
            f"{own} verdict(s) you decided or recorded evidence for are left to someone else",
            "dim",
        ))
    if not queue:
        console.print("No verdict awaits your review. '--all' also shows those nobody put a name on")
        return {}, {}
    if not _interactive():
        for item in queue:
            _print_verdict_for_review(console, item)
        console.print(Text(
            "Record a review with: episteme review ID --agree, or ID --disagree --note '...'",
            "dim",
        ))
        return {}, {}
    decided: dict[str, bool] = {}
    notes: dict[str, str] = {}
    for number, item in enumerate(queue, start=1):
        console.print(Text(f"{number} of {len(queue)}", "dim"))
        _print_verdict_for_review(console, item)
        answer = click.prompt(
            "Agree? (y)es, (n)o, (s)kip, (q)uit", type=click.Choice(["y", "n", "s", "q"]),
            show_choices=False,
        )
        if answer == "q":
            break
        if answer == "s":
            continue
        decided[item.id] = answer == "y"
        note = click.prompt(
            "Why" if answer == "n" else "Why (optional)", default="" if answer == "y" else None,
            show_default=False,
        ).strip()
        if note:
            notes[item.id] = note
    return decided, notes


def _print_verdict_for_review(console: Console, item: Verdict) -> None:
    console.print(Text.assemble(
        (f"{item.id}  {item.status}", "bold"),
        (f" by {item.decided_by}" if item.decided_by else "", "dim"),
    ))
    rows = [("claim", f"{item.observable}: {item.claim}")]
    if item.observed is not None:
        rows.append(("observed", item.observed))
    if item.outcome is not None:
        met = {True: "meets the claim", False: "does NOT meet the claim", None: "too close to call"}
        rows.append(("outcome", f"{met[item.outcome.met]}: {item.outcome.text}"))
    rows.append(("reason", item.reason or "(none given)"))
    if item.fault:
        rows.append(("at fault", f"the {item.fault}, not the hypothesis"))
    for line in item.evidence:
        rows.append(("evidence", (
            f"{line.id}  {line.value}  {line.description} ({line.status}"
            + (f", by {line.recorded_by}" if line.recorded_by else "")
            + (", cited" if line.cited else ", NOT cited") + ")"
        )))
        if line.source_read:
            rows.append(("", f"from {line.source}, read: {line.source_read}"))
    for identifier, statement in item.hypotheses:
        rows.append(("follows from", f"{identifier}  {statement}"))
    for identifier, statement in item.on_trust:
        rows.append(("untested", f"{identifier}  {statement} (everything hangs on it)"))
    for made in item.reviews:
        rows.append((
            "agrees" if made.agrees else "objects",
            f"{made.by}: {made.note or '(no reason given)'}"
            + (f"; found {_shown(made.found)}" if made.found is not None else "")
            + (f" ({made.id})" if made.id else "")
            + (f"; {made.replied_by or 'someone'} replied: {made.reply}" if made.reply else ""),
        ))
    for label, value in rows:
        console.print(Text(f"  {label:<13}", "dim"), Text(value))
    console.print()


def _read_value(text: str | None) -> object:
    """Read a number, or true or false, from the command line. Anything else is text."""
    try:
        value = json.loads(text) if text is not None else None
    except ValueError:
        return text
    return value if isinstance(value, (bool, int, float)) else text


def _interactive() -> bool:
    """Whether there is someone at a terminal to ask."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _git_name(workspace: Path) -> str | None:
    """Return git's user.name for the workspace, if git knows one."""
    try:
        done = subprocess.run(
            ["git", "config", "user.name"], cwd=workspace, capture_output=True, text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


@cli.command()
@click.argument("code")
@click.option("--reason", required=True, help="Why it is all right as it is.")
@_by
@_common_options
def accept(
    code: str, reason: str, agent_id: str | None, workspace: Path, as_json: bool
) -> None:
    """Accept the finding CODE as it is, so that it no longer counts as open.

    'validate' shows the code of each finding. The finding is open again once
    the check says something else, such as another number. A CRITICAL finding
    cannot be accepted.
    """
    with _session(workspace, agent_id) as client:
        accepted = _require(client.gateway.accept(code, reason))["resource"]
    if as_json:
        _print_json(accepted)
    else:
        click.echo(f"Accepted as {accepted['id']}: [{accepted['source']}] {accepted['finding']}")


@cli.command()
@click.argument("identifier", metavar="ID")
@_by
@_common_options
def reopen(identifier: str, agent_id: str | None, workspace: Path, as_json: bool) -> None:
    """Withdraw the acceptance ID, so that its finding is open again.

    'episteme list acceptances' shows them.
    """
    with _session(workspace, agent_id) as client:
        withdrawn = _require(client.gateway.remove("acceptance", identifier))["resource"]
    if as_json:
        _print_json(withdrawn)
    else:
        click.echo(f"Open again: [{withdrawn['source']}] {withdrawn['finding']}")


# ── History ──────────────────────────────────────────────────────


@cli.command("log")
@click.argument("identifier", metavar="[ID]", required=False)
@click.option("--limit", "-n", type=click.IntRange(min=1), default=20, show_default=True,
              help="Show at most this many changes.")
@click.option("--by", "agent_id", metavar="NAME", help="Only changes by this person or agent.")
@click.option("--since", metavar="DATE", help="Only changes from this date or time on.")
@_common_options
def log_(
    identifier: str | None, limit: int, agent_id: str | None, since: str | None,
    workspace: Path, as_json: bool,
) -> None:
    """Show what was changed, when, and by whom, latest first.

    With an ID, only what happened to that entity.
    """
    with _session(workspace) as client:
        found = _require(client.gateway.history(
            identifier, agent_id=agent_id, since=since, limit=limit,
        ))
    if as_json:
        _print_json(found)
        return
    console = _console()
    for item in found["items"]:
        _print_change(console, item)
    hidden = found["count"] - len(found["items"])
    if hidden:
        hidden = f"more than {hidden}" if found.get("more") else hidden
        console.print(Text(f"{hidden} earlier change(s): use --limit to see more", "dim"))
    elif not found["count"]:
        console.print("Nothing on record")


@cli.command()
@click.option("--prefer", type=click.Choice(["ours", "theirs"]),
              help="Which side to follow where both changed the same field.")
@_by
@_common_options
def merge(prefer: str | None, agent_id: str | None, workspace: Path, as_json: bool) -> None:
    """Combine two versions of a project after a git merge.

    Run this when git reports a conflict in the project's data folder, or when
    'validate' says that separate histories were brought together. Then add the
    files and commit. 'ours' is the branch you merged into.

    Exits with 1, and changes nothing, if a field needs a decision.
    """
    with _files(workspace) as stored:
        report = stored.merge(prefer=prefer, agent_id=agent_id)
    if as_json:
        _print_json(asdict(report))
    elif report.merged:
        click.echo("Merged")
        for key, new in report.renamed.items():
            click.echo(f"  {key.replace('/', ' ', 1)} was registered on both sides: "
                       f"theirs is now {new}")
        for key in report.kept:
            click.echo(f"  kept {key.replace('/', ' ', 1)}, which one side removed "
                       f"and the other still uses")
        click.echo("Run 'episteme validate' to see whether the two fit together")
    else:
        console = _console()
        console.print("Both sides changed these fields. Choose with --prefer, or change one side")
        for conflict in report.conflicts:
            console.print(Text(f"{conflict.entity.replace('/', ' ', 1)}, {conflict.field}", "bold"))
            console.print(Text(f"  ours:   {_shown(conflict.ours)}"))
            console.print(Text(f"  theirs: {_shown(conflict.theirs)}"))
    if not report.merged:
        sys.exit(1)


@cli.command()
@click.option("--keep", type=click.Choice(["graph", "log"]), required=True,
              help="'graph' accepts the changes and logs them, 'log' undoes them.")
@click.option("--reason", default="", help="Why the changes are right. Needed to accept them.")
@_by
@_common_options
def reconcile(
    keep: str, reason: str, agent_id: str | None, workspace: Path, as_json: bool
) -> None:
    """Settle a difference between the graph and the log.

    'validate' reports one when what is stored was changed outside Episteme.
    """
    with _files(workspace) as stored:
        changed = stored.reconcile(keep, reason=reason, agent_id=agent_id)
    if as_json:
        _print_json({"changed": changed})
    elif changed:
        done = "Accepted and logged the changes to" if keep == "graph" else "Undid the changes to"
        click.echo(f"{done} {len(changed)} entities")
    else:
        click.echo("The graph and the log already agree")


@cli.command()
@click.argument("storage")
@_common_options
def move(storage: str, workspace: Path, as_json: bool) -> None:
    """Move the record, with its log, to another STORAGE.

    That is 'files', 'sqlite', 'sqlite:PATH', or 'postgresql://...'. For a
    password, write ${NAME} (in single quotes) to have it read from an
    environment variable. The settings then name the new storage. What is in the
    old one stays there, and is no longer used.
    """
    with _files(workspace) as stored:
        stored.move_to(storage)
    if as_json:
        _print_json({"storage": storage})
    else:
        click.echo(f"Moved the record to {storage}, and set that in episteme.toml")
    if re.search(r"://[^/@:]*:(?!\$\{)[^/@]+@|[?&]password=(?!\$\{)[^&]", storage):
        click.echo(
            "The password is now in episteme.toml for all to see. To keep it out of git, put it "
            "in an environment variable, and write ${NAME} there in its place", err=True,
        )


# ── Documents ────────────────────────────────────────────────────


@cli.command()
@click.option(
    "--output", "-o", type=click.Path(file_okay=False, path_type=Path),
    help="Folder to write to. Pages of the same name are replaced. "
    "Defaults to 'views' in the project's folder.",
)
@click.option("--force", is_flag=True, help="Write every page, also those that are up to date.")
@_common_options
def render(output: Path | None, force: bool, workspace: Path, as_json: bool) -> None:
    """Write the graph as Markdown pages for people to read."""
    with _session(workspace) as client:
        paths = build_context(workspace.resolve()).paths
        output = output or paths.views_dir
        written = render_all(
            client.gateway.graph, MarkdownRenderer(ProjectValidator()), output,
            cache_path=paths.cache_dir / "render.json", force=force,
        )
    _print_changes(as_json, written, "Wrote", f"All pages in {output} are up to date")


@cli.command()
@click.argument("directory", type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--format", "format_", type=click.Choice(["csv", "json"]), default="csv", show_default=True,
    help="One CSV table per kind of entity, or one JSON file.",
)
@_common_options
def export(directory: Path, format_: str, workspace: Path, as_json: bool) -> None:
    """Export the graph to DIRECTORY, for spreadsheets and other tools.

    Files of the same name are replaced.
    """
    sink = DirectorySink(directory)
    with _session(workspace) as client:
        exporter = CsvExporter() if format_ == "csv" else JsonExporter()
        export_graph(client.gateway.graph, exporter, sink)
    if as_json:
        _print_json({"files": [str(path) for path in sink.written]})
    else:
        click.echo(f"Exported {len(sink.written)} file(s) to {directory}")


@cli.command()
@click.option(
    "--check", is_flag=True,
    help="Change nothing, and exit with 1 if a block is out of date.",
)
@_common_options
def prose(check: bool, workspace: Path, as_json: bool) -> None:
    """Bring the managed blocks in your own Markdown documents up to date.

    List the documents under 'prose' in episteme.toml, and mark a block with
    '<!-- episteme: predictions -->' and '<!-- /episteme -->'.
    """
    with _session(workspace) as client:
        context = build_context(workspace.resolve())
        files = prose_files(context)
        if not files:
            raise ValueError("No documents to update: list them under 'prose' in episteme.toml")
        syncer = MarkdownProseSync(files, render_block, root=context.workspace)
        graph = client.gateway.graph
        if not check:
            updated = sync_prose(graph, syncer)
        else:
            findings = verify_prose_sync(graph, syncer)
    if not check:
        _print_changes(as_json, updated, "Updated", "All blocks are up to date")
        return
    if as_json:
        _print_json({"findings": format_findings(findings)})
    elif findings:
        _print_findings(_console(), findings)
    else:
        click.echo("All blocks are up to date")
    if findings:
        sys.exit(1)


# ── Snapshots ────────────────────────────────────────────────────


@cli.group()
def snapshot() -> None:
    """Keep named copies of the graph, and go back to them."""


@snapshot.command("save")
@click.argument("label")
@click.option("--overwrite", is_flag=True, help="Replace a snapshot of the same name.")
@_common_options
def snapshot_save(label: str, overwrite: bool, workspace: Path, as_json: bool) -> None:
    """Keep the current graph under LABEL."""
    with _session(workspace) as client:
        client.save_snapshot(label, overwrite=overwrite)
    if as_json:
        _print_json({"saved": label})
    else:
        click.echo(f"Saved snapshot {label!r}")


@snapshot.command("load")
@click.argument("label")
@_common_options
def snapshot_load(label: str, workspace: Path, as_json: bool) -> None:
    """Go back to the snapshot LABEL.

    The graph as it is now is kept as a snapshot first, so that this can be
    undone.
    """
    with _session(workspace) as client:
        backup = client.load_snapshot(label)
    if as_json:
        _print_json({"loaded": label, "backup": backup})
    else:
        click.echo(f"Loaded snapshot {label!r}")
        click.echo(f"The previous graph is kept as {backup!r}")


@snapshot.command("list")
@_common_options
def snapshot_list(workspace: Path, as_json: bool) -> None:
    """List all snapshots, oldest first."""
    with _session(workspace) as client:
        labels = client.list_snapshots()
    if as_json:
        _print_json({"snapshots": labels})
    else:
        click.echo("\n".join(labels) if labels else "No snapshots yet")


# ── Session ──────────────────────────────────────────────────────


@contextmanager
def _session(workspace: Path, agent_id: str | None = None) -> Iterator[EpistemeClient]:
    """Open the graph of an existing workspace, saving any change at the end.

    An absent project is an error here. Taking it for an empty graph would
    report a mistyped path as healthy.
    """
    workspace = workspace.resolve()
    try:
        missing = validate_workspace(build_context(workspace))
        if missing:
            raise _CannotRun(
                "\n".join(f.message for f in missing)
                + "\nRun this from the project's folder, name it with --workspace, or start "
                "a project with 'episteme init'"
            )
        with connect(workspace=workspace, agent_id=agent_id) as client:
            yield client
    except (EpistemeClientError, OSError, ValueError) as exc:
        raise _CannotRun(str(exc)) from exc


@contextmanager
def _files(workspace: Path) -> Iterator[Workspace]:
    """Work on the stored files, which may be in no state to be opened."""
    try:
        yield Workspace(workspace.resolve())
    except (OSError, ValueError) as exc:
        raise _CannotRun(str(exc)) from exc


def _require(result: GatewayResult) -> Mapping[str, Any]:
    """Return what the gateway found or did, or say why it did not."""
    if result.status != "ok":
        raise ValueError(result.message)
    return result.data


def _exit_for(report: HealthReport) -> None:
    if report.critical_count:
        sys.exit(1)


# ── Output ───────────────────────────────────────────────────────


def _console() -> Console:
    return Console(highlight=False)


def _print_json(data: object) -> None:
    click.echo(json.dumps(data, indent=2, ensure_ascii=False))


# Text from the graph is always wrapped in Text. As a plain string, Rich would
# read "[...]" in it as markup and drop it from the output.


def _print_findings(console: Console, findings: list[Finding]) -> None:
    table = Table(box=None, show_header=False, pad_edge=False)
    table.add_column(no_wrap=True)
    table.add_column(no_wrap=True)
    table.add_column(overflow="fold")
    table.add_column(overflow="fold")
    for group in group_findings(findings):
        severity = group.severity.name
        first, count = group.findings[0], len(group.findings)
        if count == 1:
            table.add_row(
                Text(severity, _STYLES[severity]), Text(first.code, "dim"), Text(first.source),
                Text(first.message),
            )
            continue
        kinds = {f.source.partition("/")[0] for f in group.findings}
        table.add_row(
            Text(severity, _STYLES[severity]), Text(f"×{count}", "dim"),
            Text(f"{count} {kinds.pop()}" if len(kinds) == 1 else f"{count} entities"),
            Text(group.message),
        )
        table.add_row("", "", "", Text(
            ", ".join(f"{f.source.partition('/')[2] or f.source} {f.code}" for f in group.findings),
            "dim",
        ))
    if findings:
        console.print(table)


def _in_brief(resource: str, item: Mapping[str, Any]) -> Line:
    """Say in a line or two what an entity is about, and how it stands."""
    telling, *others = RESOURCE_SPECS[resource].brief
    said = [item["state"] or item["status"]] if "state" in item else [item.get("status")]
    for name in others:
        value = item[name]
        if value in (None, [], {}, "") or name == "status":
            continue
        if name == "predicted":
            value = describe_predicted(value, item["predicted_uncertainty"])
        said.append(f"{name.replace('_', ' ')}: {_shown(value)}")
    return Line(item["id"], _shown(item[telling] or ""), "; ".join(filter(None, said)))


def _print_found(lines: list[Line]) -> None:
    console = _console()
    console.print(_lines(lines, console.width) if lines else "Nothing found")


_LEFT_OUT = {"id", "sequence", "terms_at_evidence"}
"""Fields that ``show`` has in its heading, or that only the checks need."""


def _print_entity(console: Console, graph: EpistemicGraphPort, item: Mapping[str, Any]) -> None:
    resource, fields = item["resource"], item["fields"]
    links = reference_fields(resource)
    console.print(Text(f"{resource.replace('_', ' ')} {fields['id']}", "bold"))
    for name, value in fields.items():
        if name in _LEFT_OUT or value in (None, [], {}):
            continue
        label = name.replace("_", " ")
        if name == "predicted":
            value = describe_predicted(value, fields.get("predicted_uncertainty"))
        elif name == "predicted_uncertainty":
            continue
        if name == "adjudication_rationale":
            cited = [ref.partition("@")[0] for ref in value["evidence_refs"]]
            value = f"{value['text']} (by {value['authored_by'] or 'nobody named'}, " \
                    f"citing {', '.join(cited) or 'nothing'})"
        if name not in links or isinstance(value, dict):
            console.print(Text(f"  {label}: {_shown(value)}"))
            continue
        console.print(Text(f"  {label}:"))
        spec = RESOURCE_SPECS[links[name]]
        for identifier in [value] if isinstance(value, str) else value:
            linked = getattr(graph, spec.collection_attr).get(identifier)
            about = _shown(getattr(linked, spec.brief[0])) if linked else "(missing)"
            console.print(Text(f"    {identifier}  {about}"))
    if item["evidence"]:
        console.print(Text("Evidence", "bold"))
        console.print(Text(f"  {describe_evidence(item['evidence'])}"))
        for prediction in item["evidence"].predictions:
            console.print(Text(
                f"  {prediction.id}  {prediction.status.value}: {prediction.observable}, "
                f"predicted {prediction.claim}, "
                f"observed {_shown(serialize_value(prediction.observed))}"
                + ("" if prediction.outcome is None else f" ({prediction.outcome.text})")
            ))
    if item["findings"]:
        console.print(Text("Findings", "bold"))
        _print_findings(console, [f for f in item["findings"] if f.accepted is None])
        for f in item["findings"]:
            if f.accepted is not None:
                console.print(Text(f"  accepted: {f.message} (because: {f.accepted})", "dim"))


def _print_change(console: Console, item: Mapping[str, object]) -> None:
    what = item["operation"].replace("_", " ")
    console.print(
        Text(local_time(item["when"]), "dim"), Text(f"{what} {item['id']}", "bold"),
        Text(f"by {item['who']}" if item["who"] else "", "dim"),
    )
    if item.get("reason"):
        console.print(Text(f"    reason: {item['reason']}"))
    for name, (old, new) in item["changes"].items():
        if name == "review" and isinstance(new, dict):
            new = ("agrees" if new["agrees"] else "disagrees") + (
                f": {new['note']}" if new.get("note") else "")
            old = None
        value = _shown(new) if old is None else f"{_shown(old)} → {_shown(new)}"
        console.print(Text(f"    {name}: {value}"))


def _shown(value: object) -> str:
    if value is None:
        return "(empty)"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _print_changes(
    as_json: bool, changed: Mapping[str, object], verb: str, nothing: str
) -> None:
    """Report which of several things were changed."""
    done = [name for name, was_changed in changed.items() if was_changed]
    if as_json:
        _print_json({
            "changed": done, "unchanged": [name for name in changed if name not in done]
        })
    else:
        click.echo("\n".join(f"{verb} {name}" for name in done) or nothing)


def _print_verdict(console: Console, report: HealthReport) -> None:
    console.print(
        Text(report.overall, _STYLES[report.overall]),
        f"({report.critical_count} critical, {report.warning_count} warning, "
        f"{report.info_count} info)",
    )
    if report.accepted_count:
        console.print(Text(
            f"{report.accepted_count} more accepted: see 'episteme list acceptances'", "dim"
        ))


def _print_brief(console: Console, name: str, summary: Brief) -> None:
    console.print(Text.assemble((name, "bold"), "  ", (summary.health, _STYLES[summary.health])))
    console.print(Text(summary.headline))
    for section in summary.sections:
        console.print()
        console.print(Text(section.title, "bold"))
        console.print(_lines(section.lines, console.width))
        if section.more:
            console.print(Text(f"  and {section.more} more", "dim"))
    if any(section.title == "Awaiting review" for section in summary.sections):
        console.print()
        console.print(Text("'episteme review' goes through the verdicts that await review", "dim"))


def _lines(lines: list[Line], width: int) -> Table:
    """Lay out entries: details beside the texts if they fit, or else under them.

    If long IDs leave little room, the texts go under those as well.
    """
    def said(line: Line) -> Text:
        source = f"  [{line.source}]" if line.source else ""
        return Text.assemble(line.text, (source, "dim"))

    beside = 8 + max(cell_len(line.id) for line in lines) + max(
        said(line).cell_len for line in lines) + max(cell_len(line.detail) for line in lines)
    table = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2, 0, 2))
    if beside > width and 3 * max(cell_len(line.id) for line in lines) > width:
        for line in lines:
            table.add_row(Text(line.id, _STYLES.get(line.id, "bold")))
            table.add_row(Padding(Text("\n").join(
                [said(line), *([Text(line.detail, "dim")] if line.detail else [])]
            ), (0, 0, 0, 4)))
        return table
    table.add_column(no_wrap=True)
    table.add_column()
    table.add_column(style="dim")
    for line in lines:
        name, detail = Text(line.id, _STYLES.get(line.id, "")), line.detail
        if beside <= width or not detail:
            table.add_row(name, said(line), detail and Text(detail))
        else:
            table.add_row(name, Text("\n").join([said(line), Text(detail, "dim")]))
    return table


def _print_status(console: Console, summary: dict) -> None:
    metrics = summary["metrics"]
    predictions = metrics["predictions"]
    health_summary = summary["health_summary"]
    console.print(Text(summary["project_name"], "bold"), Text(health_summary, _STYLES[health_summary]))
    console.print(Text(summary["location"], "dim"))
    console.print()

    table = Table(box=None, show_header=False, pad_edge=False)
    table.add_column()
    table.add_column(justify="right")
    table.add_column(overflow="fold")
    by_status = ", ".join(f"{n} {name}" for name, n in sorted(predictions["by_status"].items()))
    for resource, spec in RESOURCE_SPECS.items():
        label = spec.collection_attr.replace("_", " ").capitalize()
        if resource == "prediction":
            table.add_row(label, str(predictions["total"]), by_status)
        else:
            table.add_row(label, str(metrics[f"{resource}_count"]), "")
    console.print(table)
    console.print()

    console.print(
        "Fully specified predictions confirmed: "
        f"{predictions['tier_a_confirmed']} of {predictions['tier_a_total']}"
    )
    if predictions["confirmed_fits"]:
        console.print(
            f"Confirmed predictions that were fitted to their data: {predictions['confirmed_fits']}"
        )
    for label, ids in (
        ("Stressed predictions", predictions["stressed"]),
        ("Quantitative hypotheses without a prediction",
         metrics["uncovered_quantitative_hypotheses"]),
        ("Empirical assumptions without a falsifiable consequence",
         metrics["empirical_assumptions_without_consequence"]),
    ):
        if ids:
            console.print(Text(f"{label}: {', '.join(ids)}"))


__all__ = ["cli"]
