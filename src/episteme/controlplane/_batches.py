"""Working out several changes that are asked for at once.

An entry of a batch is what one call would ask for: one change, or a run
together with what it showed. Entries are worked out in order, each on what the
ones before it made. One that is refused is left out, and so is whatever rests
on it, each with its own reason, so that all there is to put right is known at
once. Whether the others are then saved is for the gateway to say.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace

from ._gateway_results import Mutation, Rejected
from ._steps import Step
from ..epistemic.ports import EpistemicGraphPort

Steps = Callable[[EpistemicGraphPort, Mutation], list[Step]]
"""Works out what one entry makes of a graph, or raises ``Rejected``."""


@dataclass(frozen=True)
class Entry:
    """One thing that a batch asks for.

    Attributes:
        number: Its place in the batch, from 1.
        asked: What it asks for.
    """

    number: int
    asked: Mutation

    @property
    def identifier(self) -> str:
        """The ID of what it is about, if it says."""
        return str(self.asked.identifier or self.asked.payload.get("id") or "")

    def __str__(self) -> str:
        return f"Mutation {self.number} ({self.asked.verb} {self.asked.resource} {self.identifier!r})"


@dataclass(frozen=True)
class Done:
    """An entry that was worked out.

    Attributes:
        entry: The entry.
        steps: What it makes of the graph.
    """

    entry: Entry
    steps: list[Step]


@dataclass(frozen=True)
class LeftOut:
    """An entry that was refused, or that rests on one that was.

    Attributes:
        entry: The entry.
        refusal: Why.
    """

    entry: Entry
    refusal: Rejected

    def told(self) -> dict[str, object]:
        """Return it as plain values, for whoever asked for it."""
        return {
            "number": self.entry.number, "verb": self.entry.asked.verb,
            "resource": self.entry.asked.resource, "id": self.entry.identifier,
            "why": self.refusal.message, **(self.refusal.data or {}),
        }


def told_once(left_out: Iterable[LeftOut]) -> list[dict[str, object]]:
    """Return each entry that was left out, with a reason that several share given once."""
    first: dict[str, int] = {}
    items = []
    for each in left_out:
        number = first.setdefault(each.refusal.message, each.entry.number)
        again = {} if number == each.entry.number else {"why": f"the same as number {number}"}
        items.append({**each.told(), **again})
    return items


def said_once(said: Iterable[tuple[str, str]]) -> list[str]:
    """Join what is said about each of several things, so that nothing is said twice.

    Args:
        said: What each is about, and what is said about it.

    Returns:
        list[str]: Each of the texts once, after all that it is about.
    """
    about: dict[str, list[str]] = {}
    for name, text in said:
        about.setdefault(text, []).append(name)
    return [f"{', '.join(names)}: {text}" for text, names in about.items()]


def read_entries(
    mutations: Iterable[Mutation | Mapping[str, object]],
) -> tuple[list[Entry], dict[int, Rejected]]:
    """Read what a batch asks for.

    Args:
        mutations: The mutations, some of them perhaps as mappings.

    Returns:
        tuple[list[Entry], dict[int, Rejected]]: The entries, and why some of
            them make no sense, by number.
    """
    entries, malformed = [], {}
    for number, item in enumerate(mutations, start=1):
        try:
            entries.append(Entry(number, item if isinstance(item, Mutation) else Mutation.read(item)))
        except Rejected as refusal:
            given = item if isinstance(item, Mapping) else {}
            named = given.get("identifier") or given.get("id") or ""
            entries.append(Entry(number, Mutation(
                str(given.get("verb", "")), str(given.get("resource", "")), str(named),
            )))
            malformed[number] = refusal
    return entries, malformed


def work_out(
    graph: EpistemicGraphPort,
    entries: Iterable[Entry],
    steps: Steps,
    refused: Mapping[int, Rejected],
) -> tuple[list[Done], list[LeftOut]]:
    """Work out the entries of a batch one after the other.

    Args:
        graph: The graph before any of them.
        entries: The entries, in order.
        steps: Works out one of them.
        refused: Entries that are known to be refused, by number.

    Returns:
        tuple[list[Done], list[LeftOut]]: Those that were worked out, each on
            the graph that the one before it made, and those that were not.
    """
    done: list[Done] = []
    left_out: list[LeftOut] = []
    missing: dict[str, int] = {}
    for entry in entries:
        try:
            if entry.number in refused:
                raise refused[entry.number]
            made = steps(graph, entry.asked)
        except Rejected as refusal:
            absent = sorted(_named(entry.asked) & missing.keys())
            if absent:
                refusal = _for_want_of(absent, missing, refusal, _tried_without(graph, entry, absent, steps))
            left_out.append(LeftOut(entry, refusal))
            if entry.asked.verb == "register" and entry.identifier:
                missing[entry.identifier] = entry.number
        else:
            done.append(Done(entry, made))
            graph = made[-1].graph
    return done, left_out


def _named(mutation: Mutation) -> set[str]:
    """Return every text in a mutation that could be an ID."""
    found, left = {mutation.identifier}, [mutation.payload]
    while left:
        value = left.pop()
        if isinstance(value, str):
            found.add(value)
        elif isinstance(value, Mapping):
            left.extend([*value.keys(), *value.values()])
        elif isinstance(value, (list, tuple, set)):
            left.extend(value)
    return found


def _tried_without(
    graph: EpistemicGraphPort, entry: Entry, absent: list[str], steps: Steps
) -> str | None:
    """Return what else is wrong with an entry that names others that were left out."""
    payload = {
        name: [item for item in value if item not in absent] if isinstance(value, (list, tuple, set)) else value
        for name, value in entry.asked.payload.items()
    }
    without = replace(entry.asked, payload=payload)
    if _named(without) & set(absent):
        return None     # it is about one of them, or cannot do without it
    try:
        steps(graph, without)
    except Rejected as refusal:
        return refusal.message
    return None


def _for_want_of(
    absent: list[str], missing: Mapping[str, int], refusal: Rejected, besides: str | None
) -> Rejected:
    """Say that an entry was refused because of others, and what else is wrong with it."""
    why = "it names " + ", ".join(f"{name}, left out as number {missing[name]}" for name in absent)
    return Rejected(f"{besides}; and {why}" if besides else why, refusal.findings)


__all__ = [
    "Done", "Entry", "LeftOut", "Steps", "read_entries", "said_once", "told_once", "work_out",
]
