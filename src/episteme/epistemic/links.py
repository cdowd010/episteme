"""How records link to one another, and following those links.

A record links to another through a field that holds the other's ID, such as
a prediction's ``hypothesis_ids``. Some of these fields the graph keeps itself,
as the mirror of a link made from the other end (``BACKLINKS``): each
assumption's ``used_in_hypotheses`` mirrors the ``assumptions`` of hypotheses.
The rest are the links a record makes (``forward_fields``), along with the
evidence a verdict cites by ID.

A path is a series of steps from a record, written as field names joined by
dots. ``"hypothesis_ids.depends_on*"`` leads from a prediction to its
hypotheses and everything they depend on. ``~field`` goes the other way, to
the records whose ``field`` names this one, and ``*`` repeats a step any number
of times, none included. The checks say what they read as paths, so that a
change can be traced back to the findings it may alter (``reverse``). A path
may end with the fields that are read there: ``"hypothesis_ids:status"``, or
``"~hypothesis_ids:"`` if all that matters is which records those are.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import cache, lru_cache

from .codec import COLLECTIONS, ENTITY_TYPES, reference_fields
from .evidence import cited_ids
from .ports import GraphReader

Ref = tuple[str, str]
"""A record, as its resource and ID: ``("prediction", "P-001")``."""

# (owning resource, forward field, linked resource, backlink field)
BACKLINKS = (
    ("hypothesis", "assumptions", "assumption", "used_in_hypotheses"),
    ("hypothesis", "analyses", "analysis", "hypotheses_covered"),
    ("hypothesis", "objectives", "objective", "motivates_hypotheses"),
    ("prediction", "tests_assumptions", "assumption", "tested_by"),
    ("prediction", "independence_group", "independence_group", "member_predictions"),
    ("analysis", "uses_parameters", "parameter", "used_in_analyses"),
    ("observation", "predictions", "prediction", "observations"),
    ("observation", "experiment", "experiment", "observations"),
)

HOLDING = frozenset({
    ("hypothesis", "assumptions"),
    ("hypothesis", "depends_on"),
    ("hypothesis", "analyses"),
    ("assumption", "depends_on"),
    ("prediction", "hypothesis_ids"),
    ("prediction", "tests_assumptions"),
    ("prediction", "conditional_on"),
    ("prediction", "analyses"),
    ("prediction", "independence_group"),
    ("analysis", "uses_parameters"),
    ("pairwise_separation", "group_a"),
    ("pairwise_separation", "group_b"),
    ("pairwise_separation", "others"),
})
"""Fields without which a record would not mean the same: what they name cannot be removed.

Other links to a record that is removed are dropped.
"""

CITED = "evidence_refs"
"""The step from a prediction to the evidence its verdict cites, by ID."""

_FIELD = {CITED: "adjudication_rationale"}

ABOUT = "source"
"""The step from an acceptance to the record whose finding was accepted."""

RESTING_ON = "~depends_on*.~assumptions.~depends_on*.~hypothesis_ids"
"""From an assumption to the predictions that rest on it by way of hypotheses.

Together with ``CONDITIONED`` it is the reverse of
``GraphReader.prediction_implicit_assumptions``.
"""

CONDITIONED = "~depends_on*.~conditional_on"
"""From an assumption to the predictions conditional on it, or on what rests on it."""

EARLIER = "~superseded_by*"
"""From a hypothesis to those it took the place of, one after another. Itself included."""

_RESOURCES = {collection: resource for resource, collection in COLLECTIONS.items()}

_MIRRORED = {(target, backward): (owner, forward) for owner, forward, target, backward in BACKLINKS}


@lru_cache(maxsize=None)
def forward_fields(resource: str) -> dict[str, str]:
    """Return the fields through which a resource links to others itself.

    Args:
        resource: A canonical resource key, such as ``"prediction"``.

    Returns:
        dict[str, str]: Field name to the linked resource. Backlinks, which
            the graph keeps, are left out.
    """
    return {
        name: target for name, target in reference_fields(resource).items()
        if (resource, name) not in _MIRRORED
    }


@lru_cache(maxsize=None)
def backlinks(resource: str) -> tuple[str, ...]:
    """Return the fields of a resource that mirror links from others.

    Args:
        resource: A canonical resource key.
    """
    return tuple(name for target, name in _MIRRORED if target == resource)


@lru_cache(maxsize=None)
def linkers(resource: str) -> tuple[str, ...]:
    """Return the resources that can link to a record of ``resource``.

    Args:
        resource: A canonical resource key.

    Returns:
        tuple[str, ...]: Resources with a forward field to it, or that cite it.
            What was accepted about a record links to it too.
    """
    found = [
        other for other in ENTITY_TYPES
        if resource in forward_fields(other).values() or other == "acceptance"
        or (other == "prediction" and resource in ("observation", "analysis"))
    ]
    return tuple(found)


def outgoing(resource: str, entity: object) -> Iterator[tuple[str, str, str]]:
    """Yield each link a record makes, as field, linked resource, and ID.

    Cited evidence is given as both an observation and an analysis: a verdict
    names it by ID alone, and a link has to be known before what it names is.

    Args:
        resource: The record's resource key.
        entity: The record.
    """
    if resource == "acceptance":
        collection, _, identifier = entity.source.partition("/")
        if collection in _RESOURCES:
            yield ABOUT, _RESOURCES[collection], identifier
        return
    for name, target in forward_fields(resource).items():
        for identifier in ids_in(getattr(entity, name)):
            yield name, target, identifier
    rationale = getattr(entity, "adjudication_rationale", None) if resource == "prediction" else None
    if rationale is not None:
        for identifier in sorted(cited_ids(rationale)):
            yield CITED, "observation", identifier
            yield CITED, "analysis", identifier


def ids_in(value: object) -> Iterable[str]:
    """Return the IDs a reference field holds, whatever its shape."""
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, dict):
        return value.keys()
    return value  # type: ignore[return-value]


# ── Paths ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Step:
    """One step of a path.

    Attributes:
        field: The field followed.
        backward: Whether to go to the records whose ``field`` names this one.
        repeated: Whether the step is taken any number of times, none included.
    """

    field: str
    backward: bool = False
    repeated: bool = False

    def reversed(self, resource: str) -> Step:
        """Return the step that leads back, from where this one leads.

        Args:
            resource: The resource this step is taken from.
        """
        if self.backward or self.field == CITED:
            return Step(self.field, not self.backward, self.repeated)
        mirrored = _MIRRORED.get((resource, self.field))
        if mirrored is not None:
            return Step(mirrored[1], False, self.repeated)
        return Step(self.field, True, self.repeated)


@lru_cache(maxsize=None)
def parse(path: str) -> tuple[Step, ...]:
    """Read a path such as ``"~hypothesis_ids.depends_on*"``.

    Args:
        path: Steps joined by dots. The empty path is the record itself.
            Fields named at its end are left out of account.

    Returns:
        tuple[Step, ...]: The steps.
    """
    steps = []
    for part in filter(None, path.partition(":")[0].split(".")):
        backward = part.startswith("~")
        repeated = part.endswith("*")
        steps.append(Step(part.strip("~*"), backward, repeated))
    return tuple(steps)


def fields_read(path: str) -> frozenset[str] | None:
    """Return the fields read at the end of a path, or ``None`` for all of them."""
    _, separator, names = path.partition(":")
    return frozenset(filter(None, names.split(","))) if separator else None


def follow(graph: GraphReader, ref: Ref, step: Step) -> set[Ref]:
    """Return the records one step away from a record, without repeating.

    Args:
        graph: The graph to follow links in.
        ref: Where to start.
        step: Which link to follow.
    """
    resource, identifier = ref
    if not _lands(resource, step):
        return set()
    if step.backward:
        return {
            (owner, owner_id) for owner, owner_id, name in graph.referrers(resource, identifier)
            if name == step.field
        }
    entity = getattr(graph, COLLECTIONS[resource]).get(identifier)
    if entity is None:
        return set()
    if step.field == CITED:
        found = set()
        for cited in cited_ids(entity.adjudication_rationale) if entity.adjudication_rationale else ():
            if cited in graph.observations:
                found.add(("observation", cited))
            elif cited in graph.analyses:
                found.add(("analysis", cited))
        return found
    [target] = _lands(resource, step)
    return {(target, other) for other in ids_in(getattr(entity, step.field))}


def walk(graph: GraphReader, starts: Iterable[Ref], steps: Iterable[Step]) -> set[Ref]:
    """Return where a path leads from a set of records.

    Args:
        graph: The graph to follow links in.
        starts: Where to start.
        steps: The path.

    Returns:
        set[Ref]: The records at its end.
    """
    current = set(starts)
    for step in steps:
        found = _onward(graph, current, step)
        if step.repeated:
            while found := found - current:
                current |= found
                found = _onward(graph, found, step)
        else:
            current = found
    return current


def _onward(graph: GraphReader, refs: set[Ref], step: Step) -> set[Ref]:
    """Return the records one step away from any of several."""
    from_here = [ref for ref in refs if _lands(ref[0], step)]
    graph.expect(from_here)
    return {found for ref in from_here for found in follow(graph, ref, step)}


def reach(graph: GraphReader, ref: Ref, path: str) -> set[Ref]:
    """Return where ``path`` leads from one record, as ``walk`` does."""
    return walk(graph, (ref,), parse(path))


def leading_to(
    graph: GraphReader, starts: Iterable[Ref], paths: Iterable[str],
    wanted: Callable[[Ref], bool],
) -> set[Ref]:
    """Return those of several records from which a path leads to one that is wanted.

    One is enough, so each search goes to the end of a path before it looks
    around. The searches go on side by side, so that storage can fetch what
    the next step of each of them needs at once.

    Args:
        graph: The graph to follow links in.
        starts: Where to start.
        paths: The paths. Any of them will do. The first is followed first.
        wanted: Whether a record is one of those looked for.
    """
    ways = [parse(path) for path in paths]
    searches = {
        start: ([(start, way, 0) for way in reversed(range(len(ways)))], set())
        for start in starts
    }
    found = set()
    while searches:
        places = {start: waiting.pop() for start, (waiting, _) in searches.items()}
        graph.expect(ref for ref, _, _ in places.values())
        for start, (ref, way, taken) in places.items():
            waiting, seen = searches[start]
            onward = []
            if taken < len(ways[way]):
                step = ways[way][taken]
                # The first by ID is next, so that it is always the same one,
                # but going on along the path comes before repeating a step.
                onward = [
                    (other, way, taken if step.repeated else taken + 1)
                    for other in sorted(follow(graph, ref, step), reverse=True)
                ]
                if step.repeated:
                    onward.append((ref, way, taken + 1))
            elif wanted(ref):
                found.add(start)
                waiting.clear()
            waiting.extend(place for place in onward if place not in seen)
            seen.update(onward)
            if not waiting:
                del searches[start]
    return found


def ids(graph: GraphReader, ref: Ref, path: str, resource: str) -> set[str]:
    """Return the IDs of the records of ``resource`` that ``path`` leads to."""
    return {identifier for kind, identifier in reach(graph, ref, path) if kind == resource}


@dataclass(frozen=True)
class Either:
    """Steps that may each lead back. Which one applies depends on the resource."""

    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Point:
    """A place along a path where something is read.

    Attributes:
        kinds: The resources that can be there.
        fields: The fields that are read of them, to go on from there or at
            the end. ``None`` for all of them.
        undo: The steps back to where the path starts.
    """

    kinds: frozenset[str]
    fields: frozenset[str] | None
    undo: tuple[Either, ...]


def reverse(path: str, resource: str) -> list[Point]:
    """Say how to get back to where a path starts, from each point along it.

    A record that a check reads at some point of a path affects the findings
    on the records it can be reached from.

    Args:
        path: The path, as written for ``parse``.
        resource: The resource it starts from.

    Returns:
        list[Point]: One for the start and one for where each step leads.
    """
    kinds = frozenset({resource})
    undo: tuple[Either, ...] = ()
    steps = parse(path)
    points = []
    for number in range(len(steps) + 1):
        if number:
            step = steps[number - 1]
            landing = {(start, kind) for start in kinds for kind in _lands(start, step)}
            back_steps = {step.reversed(start) for start, _ in landing}
            reached = frozenset(kind for _, kind in landing)
            kinds = reached | kinds if step.repeated else reached
            undo = (Either(tuple(sorted(back_steps, key=lambda s: (s.field, s.backward)))),) + undo
        read = fields_read(path) if number == len(steps) else frozenset()
        if read is not None:
            read |= {
                _FIELD.get(step.field, step.field) for step, here in (
                    # The field that led here, if it is one of this record,
                    # or that leads on to more of the same.
                    *((s, s.backward or s.repeated) for s in steps[max(0, number - 1):number]),
                    *((s, not s.backward) for s in steps[number:number + 1]),
                ) if here
            }
        points.append(Point(kinds, read, undo))
    return points


def back(graph: GraphReader, ref: Ref, undo: tuple[Either, ...]) -> set[Ref]:
    """Follow the steps ``reverse`` gives, from a record that was read.

    Args:
        graph: The graph to follow links in.
        ref: The record.
        undo: The steps back, from one point of a path.

    Returns:
        set[Ref]: The records the path may have started from.
    """
    current = {ref}
    for either in undo:
        current = {found for step in either.steps for found in walk(graph, current, (step,))}
    return current


@cache
def _lands(resource: str, step: Step) -> tuple[str, ...]:
    """Return the resources a step from ``resource`` can lead to."""
    if step.field == CITED and not step.backward:
        return ("observation", "analysis") if resource == "prediction" else ()
    if step.backward:
        if step.field == CITED:
            return ("prediction",) if resource in ("observation", "analysis") else ()
        return tuple(
            owner for owner in linkers(resource)
            if forward_fields(owner).get(step.field) == resource
        )
    target = reference_fields(resource).get(step.field)
    return (target,) if target else ()


__all__ = [
    "ABOUT", "BACKLINKS", "CITED", "CONDITIONED", "EARLIER", "Either", "HOLDING", "Point", "RESTING_ON",
    "Ref", "Step", "back", "backlinks", "fields_read", "follow", "forward_fields", "ids", "ids_in",
    "leading_to", "linkers", "outgoing", "parse", "reach", "reverse", "walk",
]
