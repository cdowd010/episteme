"""Commands to say what one makes of the record: of a verdict, an idea, or a finding."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import click
from rich.text import Text

from ...client import EpistemeClient
from ...views.review import Verdict, format_verdict, review_queue
from ._shared import CannotRun, by_option, common_options, git_name, require, session
from .output import make_console, print_json, print_verdict_for_review


_Answer = tuple[bool, str | None]
"""Whether the reviewer agrees, and why."""

_Done = tuple[str, str, list[str]]
"""What was done to which reviews: its name in JSON, in words, and their IDs."""


@click.command()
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
@by_option
@common_options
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
    name = agent_id or git_name(workspace)
    with session(workspace, name) as client:
        if identifiers and (reply or verdict == "withdraw"):
            done = _follow_up(client, identifiers, reply, withdraw=verdict == "withdraw")
        else:
            if identifiers:
                if verdict is None:
                    raise CannotRun("Say --agree or --disagree")
                answers = {identifier: (verdict == "agree", note) for identifier in identifiers}
            else:
                queue = review_queue(client.gateway.graph, everything=everything, reviewer=name)
                if as_json:
                    print_json({"items": [format_verdict(item) for item in queue]})
                    return
                own = len(review_queue(client.gateway.graph, everything=everything)) - len(queue)
                answers = _go_through(queue, own)
                if not answers:
                    return
            done = _give(client, answers, found)
    if as_json:
        print_json({key: ids for key, _, ids in done})
        return
    for _, words, ids in done:
        if ids:
            click.echo(f"{words} {', '.join(ids)}")


def _follow_up(
    client: EpistemeClient, identifiers: tuple[str, ...], reply: str | None, *, withdraw: bool
) -> list[_Done]:
    """Reply to reviews, or withdraw them."""
    fields = {**({"reply": reply} if reply else {}), **({"status": "withdrawn"} if withdraw else {})}
    require(client.gateway.apply([
        {"verb": "set", "resource": "review", "identifier": identifier, "payload": fields}
        for identifier in identifiers
    ]))
    key, words = ("withdrew", "Withdrew") if withdraw else ("replied_to", "Replied to")
    return [(key, words, list(identifiers))]


def _give(client: EpistemeClient, answers: dict[str, _Answer], found: str | None) -> list[_Done]:
    """Record a review of each of several things, all or none of them."""
    if found is not None and len(answers) > 1:
        raise CannotRun("--found goes with a single ID")
    if len(answers) == 1:
        [(identifier, (agrees, note))] = answers.items()
        require(client.gateway.review(identifier, agrees, note, found=_read_value(found)))
    else:
        require(client.gateway.apply([
            {"verb": "review", "resource": client.gateway.reviewable(identifier),
             "identifier": identifier, "payload": {"agrees": agrees, "note": note}}
            for identifier, (agrees, note) in answers.items()
        ]))
    return [
        ("agreed", "Agreed with", [i for i, (agrees, _) in answers.items() if agrees]),
        ("disagreed", "Objected to", [i for i, (agrees, _) in answers.items() if not agrees]),
    ]


def _go_through(queue: list[Verdict], own: int) -> dict[str, _Answer]:
    """Show each verdict and ask what the reviewer makes of it.

    ``own`` counts the verdicts left out because the reviewer took part in them.
    """
    console = make_console()
    if own:
        console.print(Text(
            f"{own} verdict(s) you decided or recorded evidence for are left to someone else",
            "dim",
        ))
    if not queue:
        console.print("No verdict awaits your review. '--all' also shows those nobody put a name on")
        return {}
    if not _interactive():
        for item in queue:
            print_verdict_for_review(console, item)
        console.print(Text(
            "Record a review with: episteme review ID --agree, or ID --disagree --note '...'",
            "dim",
        ))
        return {}
    answers: dict[str, _Answer] = {}
    for number, item in enumerate(queue, start=1):
        console.print(Text(f"{number} of {len(queue)}", "dim"))
        print_verdict_for_review(console, item)
        answer = click.prompt(
            "Agree? (y)es, (n)o, (s)kip, (q)uit", type=click.Choice(["y", "n", "s", "q"]),
            show_choices=False,
        )
        if answer == "q":
            break
        if answer == "s":
            continue
        note = click.prompt(
            "Why" if answer == "n" else "Why (optional)", default="" if answer == "y" else None,
            show_default=False,
        ).strip()
        answers[item.id] = (answer == "y", note or None)
    return answers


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


@click.command()
@click.argument("code")
@click.option("--reason", required=True, help="Why it is all right as it is.")
@by_option
@common_options
def accept(
    code: str, reason: str, agent_id: str | None, workspace: Path, as_json: bool
) -> None:
    """Accept the finding CODE as it is, so that it no longer counts as open.

    'validate' shows the code of each finding. The finding is open again once
    the check says something else, such as another number. A CRITICAL finding
    cannot be accepted.
    """
    with session(workspace, agent_id) as client:
        accepted = require(client.gateway.accept(code, reason))["resource"]
    if as_json:
        print_json(accepted)
    else:
        click.echo(f"Accepted as {accepted['id']}: [{accepted['source']}] {accepted['finding']}")


@click.command()
@click.argument("identifier", metavar="ID")
@by_option
@common_options
def reopen(identifier: str, agent_id: str | None, workspace: Path, as_json: bool) -> None:
    """Withdraw the acceptance ID, so that its finding is open again.

    'episteme list acceptances' shows them.
    """
    with session(workspace, agent_id) as client:
        withdrawn = require(client.gateway.remove("acceptance", identifier))["resource"]
    if as_json:
        print_json(withdrawn)
    else:
        click.echo(f"Open again: [{withdrawn['source']}] {withdrawn['finding']}")
