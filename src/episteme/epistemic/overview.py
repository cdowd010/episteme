"""What a graph comes to: its findings, and what is waiting to be done.

All of it can be worked out from the graph. Going through a large one takes
long, though, so storage can keep it along with the graph, as notes, and bring
them up to date with each save: ``differences`` works out only the notes that a
change can affect. Then finding out where a project stands takes a look at the
notes, whatever its size.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from . import links
from .codec import COLLECTIONS
from .evidence import in_play, standing_observations
from .graph import EpistemicGraph
from .invariants import VALIDATORS, compare
from .ports import EpistemicGraphPort
from .reviews import awaiting_review, decided_alone, is_open, objections
from .scope import Check, Scope, each, reads
from .types import (
    DeadEndStatus,
    DiscoveryStatus,
    Finding,
    HypothesisStatus,
    ObjectiveStatus,
    PredictionStatus,
    Severity,
)

CHECKS = 3
"""Goes up whenever the same graph would get other notes than before.

Notes that were made by an older version are then made anew, and that version
is kept from adding to them. A test says when it is time.
"""

FINDINGS = "findings"
"""The list of all findings, accepted ones included, the worst first."""


@dataclass(frozen=True, order=True)
class Note:
    """Something to know about one record.

    Attributes:
        name: Which list it is on: ``FINDINGS`` or one of ``LISTS``.
        rank: What comes first on the list, the lowest. For a finding, how far
            it is from CRITICAL.
        about: The record's ID. For a finding, its ``source``.
        text: A finding's message, or nothing.
    """

    name: str
    rank: int
    about: str
    text: str = ""


class Overview(Protocol):
    """The notes on a graph."""

    def count(self, name: str) -> int:
        """Return how many notes are on a list."""
        ...

    def first(self, name: str, most: int | None = None) -> list[Note]:
        """Return the notes on a list by rank and ID, or only so many of them."""
        ...


# ── The lists ─────────────────────────────────────────────────────


def _of_status(resource: str, name: str, ranks: Mapping[object, int]) -> Check:
    """Make the check that lists the records with one of several statuses."""

    @reads(**{resource: (":status",)})
    def listed(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Note]:
        return [
            Note(name, ranks[entity.status], identifier)
            for identifier, entity in each(graph, resource, only) if entity.status in ranks
        ]

    listed.__name__ = f"list_{name}"
    return listed


def _pending(name: str, *, with_evidence: bool) -> Check:
    """Make the check that lists pending predictions, with evidence or without."""

    @reads(prediction=(":status,observations", "observations:status"))
    def listed(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Note]:
        return [
            Note(name, 0, pid) for pid, prediction in each(graph, "prediction", only)
            if prediction.status == PredictionStatus.PENDING
            and bool(standing_observations(graph, prediction)) == with_evidence
        ]

    listed.__name__ = f"list_{name}"
    return listed


@reads(prediction=("observations:recorded_by", "~prediction"))
def _awaiting_review(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Note]:
    return [
        Note("awaiting_review", 0 if decided_alone(graph, prediction) else 1, pid)
        for pid, prediction in each(graph, "prediction", only)
        if awaiting_review(graph, prediction) is not None
    ]


@reads(
    review=(
        "", "prediction:status", "hypothesis:status", "assumption:status", "discovery:status",
    ),
    prediction=("", "~prediction"),
)
def _objections(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Note]:
    return [
        Note("open_objections", 0, rid) for rid, review in each(graph, "review", only)
        if is_open(graph, review)
    ] + [
        Note("open_objections", 0, pid) for pid, prediction in each(graph, "prediction", only)
        if prediction.review is not None
        and any(not review.id for review in objections(graph, "prediction", pid))
    ]


@reads(discovery=(":status,date",))
def _discoveries(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Note]:
    return [
        Note("discoveries", -discovery.date.toordinal(), did)
        for did, discovery in each(graph, "discovery", only)
        if discovery.status != DiscoveryStatus.ARCHIVED
    ]


@reads(hypothesis=(":status,superseded_by",))
def _hypotheses(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Note]:
    ranks = {
        HypothesisStatus.ACTIVE: 0, HypothesisStatus.REVISED: 1, HypothesisStatus.DEFERRED: 2,
    }
    return [
        Note("hypotheses", ranks[hypothesis.status], hid)
        for hid, hypothesis in each(graph, "hypothesis", only) if in_play(hypothesis)
    ]


@reads(hypothesis=(":status,superseded_by", "~hypothesis_ids:status"))
def _dropped(graph: EpistemicGraphPort, only: Scope | None = None) -> list[Note]:
    notes = []
    for hid, hypothesis in each(graph, "hypothesis", only):
        if in_play(hypothesis):
            continue
        refuted = any(
            graph.predictions[pid].status == PredictionStatus.REFUTED
            for pid in links.ids(graph, ("hypothesis", hid), "~hypothesis_ids", "prediction")
        )
        notes.append(Note("dropped_or_replaced", 2 if hypothesis.superseded_by else 0 if refuted else 1, hid))
    return notes


SETTLED = (
    PredictionStatus.CONFIRMED, PredictionStatus.STRESSED, PredictionStatus.INCONCLUSIVE,
    PredictionStatus.REFUTED,
)
"""The verdicts there can be on a prediction. Each has a list by its name."""

LISTS: dict[str, Check] = {
    "discoveries": _discoveries,
    "aims": _of_status("objective", "aims", {
        ObjectiveStatus.ACTIVE: 0, ObjectiveStatus.REFINED: 0,
    }),
    "hypotheses": _hypotheses,
    "dropped_or_replaced": _dropped,
    "awaiting_verdict": _pending("awaiting_verdict", with_evidence=True),
    "awaiting_evidence": _pending("awaiting_evidence", with_evidence=False),
    "awaiting_review": _awaiting_review,
    "open_objections": _objections,
    "dead_ends": _of_status("dead_end", "dead_ends", {DeadEndStatus.ACTIVE: 0}),
    "superseded": _of_status("prediction", "superseded", {PredictionStatus.SUPERSEDED: 0}),
    **{status.value: _of_status("prediction", status.value, {status: 0}) for status in SETTLED},
}
"""What goes on each list, as checks that say what they read (see ``scope``).

``discoveries`` has the latest first, ``hypotheses`` those still in play, the
active first, and ``dropped_or_replaced`` the retracted and the replaced, first
those with a refuted prediction. ``awaiting_review`` has first the verdicts by
whoever recorded all of the evidence. On ``open_objections`` are the reviews, or
the prediction if version 0.3 kept the review with it.
"""


def finding_note(finding: Finding) -> Note:
    """Return a finding as a note."""
    rank = Severity.CRITICAL.value - finding.severity.value
    return Note(FINDINGS, rank, finding.source, finding.message)


def noted_finding(note: Note) -> Finding:
    """Return the finding that a note stands for."""
    return Finding(Severity(Severity.CRITICAL.value - note.rank), note.about, note.text)


# ── Working them out ──────────────────────────────────────────────


def notes(graph: EpistemicGraphPort) -> set[Note]:
    """Go through a whole graph and return the notes on it."""
    found = {finding_note(finding) for check in VALIDATORS for finding in check(graph)}
    return found.union(*(check(graph) for check in LISTS.values()))


def differences(
    before: EpistemicGraphPort, after: EpistemicGraphPort
) -> tuple[set[Note], set[Note]]:
    """Return what a change makes different, going through what it can affect.

    Args:
        before: The graph before the change.
        after: The graph after it.

    Returns:
        tuple[set[Note], set[Note]]: The notes that no longer hold, and those
            that do from now on.
    """
    was, now = (
        {finding_note(each) if isinstance(each, Finding) else each for each in found}
        for found in compare((*VALIDATORS, *LISTS.values()), before, after)
    )
    return was - now, now - was


def overview_of(graph: EpistemicGraphPort) -> Overview:
    """Return the notes on a graph: the stored ones if there are any.

    Args:
        graph: The graph. If it has been changed since it was read from
            storage, the notes are those on the changed graph.
    """
    stored = graph.overview
    if stored is None:
        return _WorkedOut(graph)
    if not any(True for attr in COLLECTIONS.values() for _ in getattr(graph, attr).changed()):
        return stored
    origin = EpistemicGraph(**{attr: getattr(graph, attr).origin() for attr in COLLECTIONS.values()})
    return _Amended(stored, *differences(origin, graph))


class _WorkedOut:
    """The notes on a graph, made when they are asked for."""

    def __init__(self, graph: EpistemicGraphPort) -> None:
        self._graph = graph
        self._lists: dict[str, list[Note]] = {}

    def count(self, name: str) -> int:
        return len(self.first(name))

    def first(self, name: str, most: int | None = None) -> list[Note]:
        if name not in self._lists:
            checks = VALIDATORS if name == FINDINGS else (LISTS[name],)
            self._lists[name] = sorted({
                finding_note(found) if isinstance(found, Finding) else found
                for check in checks for found in check(self._graph)
            })
        return self._lists[name][:most]


class _Amended:
    """The stored notes on a graph, with what has changed since."""

    def __init__(self, stored: Overview, gone: set[Note], new: set[Note]) -> None:
        self._stored = stored
        self._gone = gone
        self._new = new

    def count(self, name: str) -> int:
        amended = (sum(note.name == name for note in notes) for notes in (self._new, self._gone))
        added, dropped = amended
        return self._stored.count(name) + added - dropped

    def first(self, name: str, most: int | None = None) -> list[Note]:
        gone = {note for note in self._gone if note.name == name}
        held = self._stored.first(name, None if most is None else most + len(gone))
        return sorted({
            *(note for note in held if note not in gone),
            *(note for note in self._new if note.name == name),
        })[:most]


__all__ = [
    "CHECKS", "FINDINGS", "LISTS", "Note", "Overview", "SETTLED", "differences", "finding_note",
    "noted_finding", "notes", "overview_of",
]
