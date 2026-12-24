"""The history of a graph: what each change did, and what all of them add up to.

A change is described completely, so that applying every change in the
transaction log to an empty graph gives the graph as it is now. That makes it
possible to say what something used to be, to notice when the stored graph was
changed in some other way, and to combine two histories that went separate ways.

Changes are plain data, ready for the log. They map ``"<resource>/<id>"`` to:

- ``[None, {field: value}]`` for an entity that was added,
- ``[{field: value}, None]`` for one that was removed,
- ``{field: [old, new]}`` for one that was modified.

Fields that hold nothing are left out, and are ``None`` where a value is
needed. Pure functions. No I/O.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields as dataclass_fields
import json

from ._layers import may_differ
from .codec import (
    COLLECTIONS,
    build_entity,
    entity_to_dict,
    get_entity_class,
    managed_fields,
    serialize_value,
)
from .graph import EpistemicGraph
from .ports import EpistemicGraphPort

Fields = dict[str, object]
State = dict[str, Fields]
"""A graph as plain data: the fields of each entity by ``"<resource>/<id>"``."""

Changes = dict[str, object]

BASELINE = "baseline"
"""Operation of a log entry that holds the whole graph, not only what changed."""

GENESIS = "0" * 64
"""What the first entry of a chained log names as its predecessor."""


# ── Describing changes ────────────────────────────────────────────


def graph_state(graph: EpistemicGraphPort) -> State:
    """Return a graph as plain data.

    Args:
        graph: The graph.

    Returns:
        State: The fields of every entity.
    """
    return {
        f"{resource}/{identifier}": _held(entity)
        for resource, collection in COLLECTIONS.items()
        for identifier, entity in getattr(graph, collection).items()
    }


def build_graph(state: State, version: int = 0) -> EpistemicGraph:
    """Turn plain data back into a graph.

    Args:
        state: The fields of every entity.
        version: Version number for the graph.

    Returns:
        EpistemicGraph: The graph.

    Raises:
        TypeError: If an entity lacks a required field or has an unknown one.
        ValueError: If a field has a value that is not allowed.
    """
    collections: dict[str, dict] = {name: {} for name in COLLECTIONS.values()}
    for key, fields in state.items():
        resource, _, _ = key.partition("/")
        entity = build_entity(resource, fields)
        collections[COLLECTIONS[resource]][entity.id] = entity
    return EpistemicGraph(version=version, **collections)


def changes_between(before: EpistemicGraphPort, after: EpistemicGraphPort) -> Changes:
    """Describe what turns one graph into another.

    Args:
        before: The graph as it was.
        after: The graph as it is.

    Returns:
        Changes: One item per entity that differs. Entities the two graphs
            share are not looked into, which makes this cheap for the graphs
            before and after a mutation.
    """
    changes: Changes = {}
    for resource, collection in COLLECTIONS.items():
        old, new = getattr(before, collection), getattr(after, collection)
        if old is new:
            continue
        for identifier in may_differ(old, new):
            was, now = old.get(identifier), new.get(identifier)
            if was is now:
                continue
            change = _difference(
                None if was is None else _held(was), None if now is None else _held(now)
            )
            if change:
                changes[f"{resource}/{identifier}"] = change
    return changes


def state_changes(before: State, after: State) -> Changes:
    """Describe what turns one state into another.

    Args:
        before: The state as it was.
        after: The state as it is.

    Returns:
        Changes: One item per entity that differs.
    """
    return {
        key: change for key in _in_order(before, after)
        if (change := _difference(before.get(key), after.get(key)))
    }


def visible_changes(key: str, change: object) -> dict[str, tuple[object, object]]:
    """Return the part of a change to one entity that someone made on purpose.

    Args:
        key: ``"<resource>/<id>"`` of the entity.
        change: What happened to it.

    Returns:
        dict[str, tuple[object, object]]: Old and new value by field, without
            the fields that the graph maintains by itself, and without those
            of an added or removed entity that have their default value.
    """
    resource = key.partition("/")[0]
    shown = {
        f.name for f in dataclass_fields(get_entity_class(resource)) if f.metadata.get("in_history")
    }
    hidden = {"id", *managed_fields(resource)} - shown
    if isinstance(change, Mapping):
        pairs = {name: (old, new) for name, (old, new) in change.items()}
    else:
        old, new = (side or {} for side in change)
        pairs = {name: (old.get(name), new.get(name)) for name in _in_order(old, new)}
        hidden |= {
            f.name for f in dataclass_fields(get_entity_class(resource))
            if f.default is not None and serialize_value(f.default) in pairs.get(f.name, ())
        }
    return {name: pair for name, pair in pairs.items() if name not in hidden}


# ── Reading a log ─────────────────────────────────────────────────


@dataclass
class History:
    """What the entries of a log add up to.

    Attributes:
        ends: The state each line of history leads to, by the hash of its last
            entry, in the order in which the lines begin. There is one, unless
            separate histories were brought together and not merged. A state is
            ``None`` if the log does not say, because it is from before changes
            were logged in full.
        forks: The state at each entry that several others follow on from.
        parents: The entries each entry follows on from, by hash.
    """

    ends: dict[str, State | None] = field(default_factory=dict)
    forks: dict[str, State | None] = field(default_factory=dict)
    parents: dict[str, tuple[str, ...]] = field(default_factory=dict)


def read_history(entries: Iterable[Mapping[str, object]]) -> History:
    """Work out what a log's entries add up to.

    Args:
        entries: The entries, oldest first. Those without hashes are taken to
            follow on from the one before them.

    Returns:
        History: The resulting states.
    """
    chain: list[tuple[str, tuple[str, ...], Mapping[str, object]]] = []
    last = GENESIS
    for number, entry in enumerate(entries):
        parents = (entry.get("prev_hash") or last,)
        if entry.get("merged_hash"):
            parents += (entry["merged_hash"],)
        last = entry.get("entry_hash") or f"entry {number}"
        chain.append((last, parents, entry))

    followers = Counter(parent for _, parents, _ in chain for parent in parents)
    history = History()
    states: dict[str, State | None] = {GENESIS: {}}
    started: dict[str, int] = {GENESIS: 0}
    for number, (own, parents, entry) in enumerate(chain):
        main = parents[0]
        state = states.get(main)
        for parent in parents:
            if followers[parent] > 1:
                history.forks[parent] = states.get(parent)
            else:
                states.pop(parent, None)    # a copy of it is not needed again
        if followers[main] > 1 and state is not None:
            state = dict(state)
        states[own] = _apply(state, entry)
        started[own] = number if followers[main] > 1 else started.get(main, number)
        history.parents[own] = parents
    ends = [own for own, _, _ in chain if not followers[own]]
    history.ends = {own: states[own] for own in sorted(ends, key=started.__getitem__)}
    return history


def common_ancestor(history: History, one: str, other: str) -> str:
    """Return the last entry that two lines of history have in common.

    Args:
        history: The history both belong to.
        one: Hash of an entry.
        other: Hash of another entry.

    Returns:
        str: The hash of the entry, or ``GENESIS``.
    """
    shared = _ancestry(history, one) & _ancestry(history, other)
    for own in reversed(history.parents):
        if own in shared:
            return own
    return GENESIS


def _ancestry(history: History, own: str) -> set[str]:
    seen: set[str] = set()
    waiting = [own]
    while waiting:
        current = waiting.pop()
        if current not in seen:
            seen.add(current)
            waiting.extend(history.parents.get(current, ()))
    return seen


def _apply(state: State | None, entry: Mapping[str, object]) -> State | None:
    """Apply one entry to a state. Entities are replaced, never modified."""
    changes = entry.get("changes")
    if entry.get("operation") == BASELINE:
        state = {}
    if state is None or not isinstance(changes, Mapping):
        return None
    for key, change in changes.items():
        if isinstance(change, Mapping):
            fields = {**state.get(key, {}), **{name: new for name, (_, new) in change.items()}}
            state[key] = {name: value for name, value in fields.items() if value is not None}
        elif change[1] is None:
            state.pop(key, None)
        else:
            state[key] = change[1]
    return state


# ── Private helpers ───────────────────────────────────────────────


def _held(entity: object) -> Fields:
    """Return the fields of an entity that hold something."""
    return {
        name: value for name, value in entity_to_dict(entity).items()
        if value is not None and value != [] and value != {}
    }


def _difference(old: Fields | None, new: Fields | None) -> object:
    """Describe the change of one entity. Empty if there is none."""
    if old is None or new is None:
        return None if old is new else [old, new]
    return {
        name: [old.get(name), new.get(name)]
        for name in _in_order(old, new) if not same(old.get(name), new.get(name))
    }


def same(one: object, other: object) -> bool:
    """Whether two stored values are the same, ``NaN`` included.

    Args:
        one: A value in its stored form.
        other: Another.

    Returns:
        bool: ``True`` if they are.
    """
    return one == other or json.dumps(one, sort_keys=True) == json.dumps(other, sort_keys=True)


def _in_order(old: Iterable, new: Iterable) -> list:
    """Return the keys of both, each once, in the order they have there."""
    return list(dict.fromkeys([*old, *new]))


__all__ = [
    "BASELINE",
    "Changes",
    "GENESIS",
    "History",
    "State",
    "build_graph",
    "changes_between",
    "common_ancestor",
    "graph_state",
    "read_history",
    "same",
    "state_changes",
    "visible_changes",
]
