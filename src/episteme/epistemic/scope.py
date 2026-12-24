"""Checking only what a change can affect.

Each finding is about one record, and each check says what it reads to reach
it: paths from that record, along its links (see ``links``). A check reads
nothing else. So when records change, the findings that can differ are those
on the records from which a path reaches a changed one, and only those need
checking again. On a graph of any size, a change costs what it touches.

``check_change`` relies on two things, which tests confirm for every check:
that a check given a scope gives the same findings on those records as it
does on the whole graph, and that a check finds nothing different anywhere a
change cannot reach by the paths it declares.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping
from typing import TypeVar

from ._layers import may_differ
from .codec import COLLECTIONS
from .links import Ref, back, reverse
from .ports import EpistemicGraphPort

Scope = Mapping[str, Collection[str]]
"""IDs by resource: the records to check, such as ``{"prediction": {"P-1"}}``."""

Check = TypeVar("Check", bound=Callable[..., object])


def reads(**paths: tuple[str, ...]) -> Callable[[Check], Check]:
    """Say which records a check reports on, and what it reads to do so.

    Args:
        **paths: For each resource the check reports on, the paths it reads
            from such a record. The record itself is always read.

    Returns:
        A decorator that records this on the check, as ``reads``.
    """
    def mark(check: Check) -> Check:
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
    for identifier in sorted(only.get(resource, ())):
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
    check: Callable[..., object],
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
        for path in ("", *paths):
            for kinds, undo in _reversed(path, resource):
                for ref in records:
                    if ref[0] not in kinds:
                        continue
                    for graph in (before, after):
                        key = (id(graph), ref, undo)
                        if key not in walked:
                            walked[key] = back(graph, ref, undo)
                        scope.setdefault(resource, set()).update(
                            identifier for kind, identifier in walked[key] if kind == resource
                        )
    return scope


_REVERSED: dict[tuple[str, str], list] = {}


def _reversed(path: str, resource: str) -> list:
    key = (path, resource)
    if key not in _REVERSED:
        _REVERSED[key] = reverse(path, resource)
    return _REVERSED[key]


__all__ = ["Scope", "affected", "changed", "each", "reads"]
