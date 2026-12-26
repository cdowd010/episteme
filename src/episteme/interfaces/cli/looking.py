"""Commands that look at the record, and change nothing."""
from __future__ import annotations

from pathlib import Path
import sys

import click
from rich.text import Text

from ...controlplane.gateway import RESOURCE_SPECS
from ...epistemic.codec import COLLECTIONS, serialize_value
from ...epistemic.overview import overview_of
from ...views.brief import Line, format_brief
from ...views.evidence import evidence_summary
from ...views.health import HealthReport, format_findings, format_health_dict, summarize_findings
from ...views.status import format_status_dict, get_status
from ..standing import where_it_stands, with_state
from ._shared import common_options, git_name, require, session
from .output import (
    in_brief,
    make_console,
    print_brief,
    print_change,
    print_entity,
    print_findings,
    print_found,
    print_json,
    print_status,
    print_verdict,
    shown,
)


_KINDS = {
    **{resource: resource for resource in RESOURCE_SPECS},
    **{COLLECTIONS[resource]: resource for resource in RESOURCE_SPECS},
}


def _kind(context: click.Context, parameter: click.Parameter, value: str | None) -> str | None:
    """Accept a kind of entity in the singular or plural, with '-' or '_'."""
    if value is None:
        return None
    try:
        return _KINDS[value.lower().replace("-", "_")]
    except KeyError:
        known = ", ".join(COLLECTIONS[resource] for resource in RESOURCE_SPECS)
        raise click.BadParameter(f"{value!r} is not one of {known}") from None


@click.command()
@common_options
def health(workspace: Path, as_json: bool) -> None:
    """Give the overall verdict, and what is CRITICAL."""
    with session(workspace) as client:
        report = summarize_findings(client.validate(include_accepted=True))
    if as_json:
        print_json(format_health_dict(report))
    else:
        console = make_console()
        print_verdict(console, report)
        print_findings(console, report.findings[:report.critical_count])
    _exit_for(report)


@click.command()
@common_options
def validate(workspace: Path, as_json: bool) -> None:
    """Run every check and list all findings."""
    with session(workspace) as client:
        report = summarize_findings(client.validate(include_accepted=True, thorough=True))
        waiting = overview_of(client.gateway.graph).count("awaiting_review")
    if as_json:
        print_json(format_health_dict(report))
    else:
        console = make_console()
        print_findings(console, report.findings)
        print_verdict(console, report)
        if waiting:
            console.print(Text(
                f"{waiting} verdict(s) await review: 'episteme review' goes through them", "dim"
            ))
    _exit_for(report)


@click.command()
@click.option("--counts", is_flag=True, help="How many of each kind of entity there are instead.")
@click.option("--since", metavar="WHEN", help="Show what changed since this date or time.")
@click.option(
    "--by", "agent_id", envvar="EPISTEME_AGENT_ID", metavar="NAME",
    help="Who you are, to see first what concerns your own work. Also read from "
         "EPISTEME_AGENT_ID, or from git.",
)
@common_options
def status(
    counts: bool, since: str | None, agent_id: str | None, workspace: Path, as_json: bool
) -> None:
    """Say where the project stands, and what is waiting to be done."""
    with session(workspace, agent_id or git_name(workspace)) as client:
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
        print_json(summary if counts else format_brief(found))
    elif counts:
        print_status(make_console(), summary)
    else:
        print_brief(make_console(), workspace.resolve().name, found)


@click.command("list")
@click.argument("resource", metavar="KIND", callback=_kind)
@click.option("--status", help="Only those with this status.")
@common_options
def list_(resource: str, status: str | None, workspace: Path, as_json: bool) -> None:
    """List what is recorded of one KIND, such as hypotheses or dead-ends."""
    with session(workspace) as client:
        found = require(client.gateway.list(resource, **({"status": status} if status else {})))
        found["items"] = with_state(client.gateway.graph, resource, found["items"])
    if as_json:
        print_json(found)
        return
    print_found([in_brief(resource, item) for item in found["items"]])


@click.command()
@click.argument("words", nargs=-1, required=True)
@click.option("--kind", "resource", metavar="KIND", callback=_kind,
              help="Only one kind of entity, such as hypotheses.")
@common_options
def search(words: tuple[str, ...], resource: str | None, workspace: Path, as_json: bool) -> None:
    """Find entities that contain all of WORDS."""
    with session(workspace) as client:
        found = require(client.gateway.search(" ".join(words), resource))
    if as_json:
        print_json(found)
        return
    print_found([
        Line(item["id"], shown(item["text"]), ", ".join(filter(None, (
            item["resource"].replace("_", " "), item.get("status"),
            f"found in its {item['field'].replace('_', ' ')}",
        ))))
        for item in found["items"]
    ])


@click.command()
@click.argument("identifier", metavar="ID")
@common_options
def show(identifier: str, workspace: Path, as_json: bool) -> None:
    """Show everything about the entity ID: its fields, links, and findings."""
    with session(workspace) as client:
        graph = client.gateway.graph
        found = [
            resource for resource in RESOURCE_SPECS
            if identifier in getattr(graph, COLLECTIONS[resource])
        ]
        if not found:
            raise ValueError(f"There is nothing with the ID {identifier!r}")
        findings = client.validate(include_accepted=True)
        shown = []
        for resource in found:
            source = f"{COLLECTIONS[resource]}/{identifier}"
            shown.append({
                "resource": resource,
                "fields": with_state(
                    graph, resource, [require(client.gateway.get(resource, identifier))["resource"]]
                )[0],
                "findings": [f for f in findings if f.source == source],
                "evidence": evidence_summary(graph, identifier)
                if resource == "hypothesis" else None,
            })
        if not as_json:
            for number, item in enumerate(shown):
                if number:
                    click.echo()
                print_entity(make_console(), graph, item)
    if as_json:
        print_json({"items": [
            {**item, "findings": format_findings(item["findings"]),
             "evidence": serialize_value(item["evidence"])}
            for item in shown
        ]})


@click.command("log")
@click.argument("identifier", metavar="[ID]", required=False)
@click.option("--limit", "-n", type=click.IntRange(min=1), default=20, show_default=True,
              help="Show at most this many changes.")
@click.option("--by", "agent_id", metavar="NAME", help="Only changes by this person or agent.")
@click.option("--since", metavar="DATE", help="Only changes from this date or time on.")
@common_options
def log_(
    identifier: str | None, limit: int, agent_id: str | None, since: str | None,
    workspace: Path, as_json: bool,
) -> None:
    """Show what was changed, when, and by whom, latest first.

    With an ID, only what happened to that entity.
    """
    with session(workspace) as client:
        found = require(client.gateway.history(
            identifier, agent_id=agent_id, since=since, limit=limit,
        ))
    if as_json:
        print_json(found)
        return
    console = make_console()
    for item in found["items"]:
        print_change(console, item)
    hidden = found["count"] - len(found["items"])
    if hidden:
        hidden = f"more than {hidden}" if found.get("more") else hidden
        console.print(Text(f"{hidden} earlier change(s): use --limit to see more", "dim"))
    elif not found["count"]:
        console.print("Nothing on record")


def _exit_for(report: HealthReport) -> None:
    if report.critical_count:
        sys.exit(1)
