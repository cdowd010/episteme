"""Checking only what a change can affect.

Each finding is about one record, and each check says what it reads to reach
it: paths from that record, along its links (see ``links``). A check reads
nothing else. So when records change, the findings that can differ are those
on the records from which a path reaches a changed one, and only those need
checking again. On a graph of any size, a change costs what it touches. Much
may rest on one record, so a check also says which fields it reads where that
is not all of them: a new observation changes the prediction it bears on, but
not in a way that matters to the assumptions the prediction rests on.

``check_change`` relies on two things, which tests confirm for every check:
that a check given a scope gives the same findings on those records as it
does on the whole graph, and that a check finds nothing different anywhere a
change cannot reach by the paths it declares.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import fields
from typing import TypeVar

from ._layers import may_differ
from .codec import COLLECTIONS
from .links import Point, Ref, back, reverse
from .ports import EpistemicGraphPort

Scope = Mapping[str, Collection[str]]
"""IDs by resource: the records to check, such as ``{"prediction": {"P-1"}}``."""

Check = Callable[..., list]
"""A check: takes a graph and a scope, and returns what it finds."""

_Marked = TypeVar("_Marked", bound=Check)


def reads(**paths: tuple[str, ...]) -> Callable[[_Marked], _Marked]:
    """Say which records a check reports on, and what it reads to do so.

    Args:
        **paths: For each resource the check reports on, the paths it reads
            from such a record. The record itself is always read: all of it,
            unless a path such as ``":status"`` says which fields.

    Returns:
        A decorator that records this on the check, as ``reads``.
    """
    def mark(check: _Marked) -> _Marked:
        check.reads = {resource: tuple(found) for resource, found in paths.items()}  # type: ignore[attr-defined]
        return check
    return mark


def each(
    graph: EpistemicGraphPort, resource: str, only: Scope | None
) -> Iterator[tuple[str, object]]:
    """Yield the records of a resource that a check should look at.

    Args:
        graph: The graph.
        resource: Which records, such as ``"prediction"``.
        only: The scope, or ``None`` for all of them.

    Yields:
        tuple[str, object]: ID and record. All of them in the order of the
            collection, or those in scope that exist, sorted.
    """
    collection = getattr(graph, COLLECTIONS[resource])
    if only is None:
        yield from collection.items()
        return
    identifiers = sorted(only.get(resource, ()))
    graph.expect((resource, identifier) for identifier in identifiers)
    for identifier in identifiers:
        entity = collection.get(identifier)
        if entity is not None:
            yield identifier, entity


def changed(before: EpistemicGraphPort, after: EpistemicGraphPort) -> set[Ref]:
    """Return the records that differ between two graphs.

    Cheap for graphs whose collections were changed from the same ones (see
    ``_layers.Layer``), as the graphs before and after a mutation are.

    Args:
        before: One graph.
        after: The other.

    Returns:
        set[Ref]: Records added, removed, or replaced.
    """
    found: set[Ref] = set()
    for resource, attr in COLLECTIONS.items():
        old, new = getattr(before, attr), getattr(after, attr)
        if old is new:
            continue
        for identifier in may_differ(old, new):
            if old.get(identifier) is not new.get(identifier):
                found.add((resource, identifier))
    return found


def affected(
    check: Check,
    before: EpistemicGraphPort,
    after: EpistemicGraphPort,
    records: Collection[Ref],
    walked: dict | None = None,
) -> dict[str, set[str]]:
    """Return the records on which a check's findings may differ after a change.

    Args:
        check: A check marked with ``reads``.
        before: The graph before the change.
        after: The graph after it.
        records: What changed (see ``changed``).
        walked: Where to keep walks already made, to share them between checks.

    Returns:
        dict[str, set[str]]: The scope to check again.
    """
    walked = {} if walked is None else walked
    scope: dict[str, set[str]] = {}
    for resource, paths in check.reads.items():  # type: ignore[attr-defined]
        own = () if any(path.startswith(":") for path in paths) else ("",)
        for path in (*own, *paths):
            for point in _reversed(path, resource):
                for ref in records:
                    if ref[0] not in point.kinds or not _matters(point, ref, before, after, walked):
                        continue
                    for graph in (before, after):
                        key = (id(graph), ref, point.undo)
                        if key not in walked:
                            walked[key] = back(graph, ref, point.undo)
                        scope.setdefault(resource, set()).update(
                            identifier for kind, identifier in walked[key] if kind == resource
                        )
    return scope


def _matters(
    point: Point, ref: Ref, before: EpistemicGraphPort, after: EpistemicGraphPort, walked: dict
) -> bool:
    """Whether what changed about a record is read at some point of a path."""
    if point.fields is None:
        return True
    if ref not in walked:
        old, new = (getattr(graph, COLLECTIONS[ref[0]]).get(ref[1]) for graph in (before, after))
        walked[ref] = None if old is None or new is None else frozenset(
            f.name for f in fields(old) if getattr(old, f.name) != getattr(new, f.name)
        )
    return walked[ref] is None or not point.fields.isdisjoint(walked[ref])


_REVERSED: dict[tuple[str, str], list[Point]] = {}


def _reversed(path: str, resource: str) -> list[Point]:
    key = (path, resource)
    if key not in _REVERSED:
        _REVERSED[key] = reverse(path, resource)
    return _REVERSED[key]


__all__ = ["Check", "Scope", "affected", "changed", "each", "reads"]
