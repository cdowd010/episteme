"""How the commands print what they found."""
from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any

import click
from rich.cells import cell_len
from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from ...controlplane.gateway import RESOURCE_SPECS
from ...epistemic.codec import COLLECTIONS, reference_fields, serialize_value
from ...epistemic.criteria import describe_predicted
from ...epistemic.ports import GraphReader
from ...epistemic.types import Finding
from ...views.brief import Brief, Line, local_time
from ...views.evidence import EvidenceSummary, describe_evidence
from ...views.health import HealthReport, group_findings
from ...views.review import Verdict


_STYLES = {
    "CRITICAL": "bold red",
    "WARNING": "yellow",
    "WARNINGS": "yellow",
    "INFO": "dim",
    "HEALTHY": "green",
}


_LEFT_OUT = {"id", "sequence", "terms_at_evidence", "predicted_uncertainty"}
"""Fields that ``show`` has in its heading or with another field, or that only the checks need."""


def make_console() -> Console:
    return Console(highlight=False)


def print_json(data: object) -> None:
    click.echo(json.dumps(data, indent=2, ensure_ascii=False))


# Text from the graph is always wrapped in Text. As a plain string, Rich would
# read "[...]" in it as markup and drop it from the output.


def print_findings(console: Console, findings: list[Finding]) -> None:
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


def in_brief(resource: str, item: Mapping[str, Any]) -> Line:
    """Say in a line or two what an entity is about, and how it stands."""
    telling, *others = RESOURCE_SPECS[resource].brief
    said = [item["state"] or item["status"]] if "state" in item else [item.get("status")]
    for name in others:
        value = item[name]
        if value in (None, [], {}, "") or name == "status":
            continue
        if name == "predicted":
            value = describe_predicted(value, item["predicted_uncertainty"])
        said.append(f"{name.replace('_', ' ')}: {shown(value)}")
    return Line(item["id"], shown(item[telling] or ""), "; ".join(filter(None, said)))


def print_found(lines: list[Line]) -> None:
    console = make_console()
    console.print(_lines(lines, console.width) if lines else "Nothing found")


def print_entity(console: Console, graph: GraphReader, item: Mapping[str, Any]) -> None:
    """Print everything about an entity: its fields, its evidence, and the findings on it."""
    resource, fields = item["resource"], item["fields"]
    links = reference_fields(resource)
    console.print(Text(f"{resource.replace('_', ' ')} {fields['id']}", "bold"))
    for name, value in fields.items():
        if name in _LEFT_OUT or value in (None, [], {}):
            continue
        label = name.replace("_", " ")
        if name in links and not isinstance(value, dict):
            console.print(Text(f"  {label}:"))
            for identifier in [value] if isinstance(value, str) else value:
                console.print(Text(f"    {identifier}  {_about(graph, links[name], identifier)}"))
        else:
            console.print(Text(f"  {label}: {_field(name, value, fields)}"))
    if item["evidence"]:
        _print_evidence(console, item["evidence"])
    if item["findings"]:
        console.print(Text("Findings", "bold"))
        print_findings(console, [f for f in item["findings"] if f.accepted is None])
        for f in item["findings"]:
            if f.accepted is not None:
                console.print(Text(f"  accepted: {f.message} (because: {f.accepted})", "dim"))


def _field(name: str, value: Any, fields: Mapping[str, Any]) -> str:
    """Return a field's value as it is to be read."""
    if name == "predicted":
        return shown(describe_predicted(value, fields.get("predicted_uncertainty")))
    if name == "adjudication_rationale":
        cited = [ref.partition("@")[0] for ref in value["evidence_refs"]]
        return (
            f"{value['text']} (by {value['authored_by'] or 'nobody named'}, "
            f"citing {', '.join(cited) or 'nothing'})"
        )
    return shown(value)


def _about(graph: GraphReader, resource: str, identifier: str) -> str:
    """Return what tells most about an entity, or that there is none with this ID."""
    linked = getattr(graph, COLLECTIONS[resource]).get(identifier)
    return shown(getattr(linked, RESOURCE_SPECS[resource].brief[0])) if linked else "(missing)"


def _print_evidence(console: Console, evidence: EvidenceSummary) -> None:
    console.print(Text("Evidence", "bold"))
    console.print(Text(f"  {describe_evidence(evidence)}"))
    for prediction in evidence.predictions:
        console.print(Text(
            f"  {prediction.id}  {prediction.status.value}: {prediction.observable}, "
            f"predicted {prediction.claim}, "
            f"observed {shown(serialize_value(prediction.observed))}"
            + ("" if prediction.outcome is None else f" ({prediction.outcome.text})")
        ))


def print_change(console: Console, item: Mapping[str, object]) -> None:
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
        value = shown(new) if old is None else f"{shown(old)} → {shown(new)}"
        console.print(Text(f"    {name}: {value}"))


def shown(value: object) -> str:
    if value is None:
        return "(empty)"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def print_changes(
    as_json: bool, changed: Mapping[str, object], verb: str, nothing: str
) -> None:
    """Report which of several things were changed."""
    done = [name for name, was_changed in changed.items() if was_changed]
    if as_json:
        print_json({
            "changed": done, "unchanged": [name for name in changed if name not in done]
        })
    else:
        click.echo("\n".join(f"{verb} {name}" for name in done) or nothing)


def print_verdict(console: Console, report: HealthReport) -> None:
    console.print(
        Text(report.overall, _STYLES[report.overall]),
        f"({report.critical_count} critical, {report.warning_count} warning, "
        f"{report.info_count} info)",
    )
    if report.accepted_count:
        console.print(Text(
            f"{report.accepted_count} more accepted: see 'episteme list acceptances'", "dim"
        ))


def print_brief(console: Console, name: str, summary: Brief) -> None:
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


def print_status(console: Console, summary: dict) -> None:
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
    for resource in RESOURCE_SPECS:
        label = COLLECTIONS[resource].replace("_", " ").capitalize()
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


def print_verdict_for_review(console: Console, item: Verdict) -> None:
    console.print(Text.assemble(
        (f"{item.id}  {item.status}", "bold"),
        (f" by {item.decided_by}" if item.decided_by else "", "dim"),
    ))
    rows = [("claim", f"{item.observable}: {item.claim}")]
    if item.evidence_kind:
        rows.append(("made as", item.evidence_kind.replace("_", " ")))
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
        if line.methodology:
            rows.append(("", f"how: {line.methodology}"))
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
            + (f"; found {shown(made.found)}" if made.found is not None else "")
            + (f" ({made.id})" if made.id else "")
            + (f"; {made.replied_by or 'someone'} replied: {made.reply}" if made.reply else ""),
        ))
    for label, value in rows:
        console.print(Text(f"  {label:<13}", "dim"), Text(value))
    console.print()
