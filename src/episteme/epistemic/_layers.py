"""Collections that keep what changed apart from what they were read from.

Each collection of a graph is a ``Layer``: the changes made to it, over the
collection it started from, which is never modified. Copying a layer copies
only the changes, so a change to a graph costs what was changed, whatever the
size of the graph. That collection can be a plain dict, or a mapping that
reads records from a database as they are asked for (``StoredCollection``).
"""
from __future__ import annotations

from collections.abc import (
    ItemsView,
    Iterable,
    Iterator,
    KeysView,
    Mapping,
    MutableMapping,
    Sequence,
    ValuesView,
)
from heapq import merge
from math import isqrt
from typing import Protocol, runtime_checkable

from .links import outgoing

_GONE = object()
_MISSING = object()


@runtime_checkable
class StoredCollection(Protocol):
    """A collection that storage provides, as a graph's starting point.

    A mapping of IDs to records, which a graph never modifies, and which can
    say a few more things without going through all of it.
    """

    def likely(self, pieces: Sequence[str]) -> Iterator[str]:
        """Yield the IDs, in order, of the records that may have some text in them.

        None that has it may be left out, but others can be among them.

        Args:
            pieces: Texts that all have to occur in the record as JSON has it.
                Links that the graph keeps up at the other end
                (``links.BACKLINKS``) are not looked at.
        """
        ...

    def saying(self, words: Sequence[str]) -> Iterator[str]:
        """Yield the IDs, in order, of the records in which someone wrote some words.

        Here too, others can be among them.

        Args:
            words: What has to occur in the text of the record, in any order
                (see ``codec.written``). In lower case.
        """
        ...

    def near(self, starts: Sequence[str], most: int) -> Iterator[str]:
        """Yield the IDs, in order, of the records a new one may have much in common with.

        All of them, if there are at most ``most``. Otherwise about as many of
        those added or changed last, and some whose IDs begin with one of
        ``starts``.

        Args:
            starts: What the IDs of related records may begin with.
            most: How many there may be for all of them to be looked at.
        """
        ...

    def expect(self, identifier: str) -> None:
        """Take note that a record is about to be read, to fetch several at once."""
        ...

    def referrers(self, target: tuple[str, str]) -> list[tuple[str, str]]:
        """Return ``(ID, field)`` for each record here that links to ``target``.

        Args:
            target: The record linked to, as resource and ID.
        """
        ...


class _Base:
    """What all the layers over one collection share: it, and its index."""

    __slots__ = ("mapping", "resource", "_index", "stored")

    def __init__(self, resource: str, mapping: Mapping) -> None:
        self.resource = resource
        self.mapping = mapping
        self._index: dict[tuple[str, str], list[tuple[str, str]]] | None = None
        self.stored = type(mapping) is not dict and isinstance(mapping, StoredCollection)

    def referrers(self, target: tuple[str, str]) -> list[tuple[str, str]]:
        if self.stored:
            return self.mapping.referrers(target)
        if self._index is None:
            index: dict[tuple[str, str], list[tuple[str, str]]] = {}
            for identifier, entity in self.mapping.items():
                for name, kind, other in outgoing(self.resource, entity):
                    index.setdefault((kind, other), []).append((identifier, name))
            self._index = index
        return self._index.get(target, [])


class Layer(MutableMapping):
    """A collection: its changes, over the collection they were made to.

    Behaves as a dict does, the order of its keys included.

    Args:
        resource: What it holds, such as ``"prediction"``.
        base: The collection it starts from. Never modified.
    """

    __slots__ = (
        "_base", "_changes", "_added", "_moved", "_growth",
        "_linked", "_links", "_unlinked", "_state", "_from", "_recent",
    )

    def __init__(self, resource: str, base: Mapping | None = None) -> None:
        self._base = _Base(resource, {} if base is None else base)
        self._changes: dict = {}
        self._added: set = set()
        self._moved: set = set()
        self._growth = 0
        # What links where among the changes, and what each of them links to.
        # Copies share these, so they are replaced, never changed. What has
        # been set since is worked in once somebody asks.
        self._linked: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self._links: dict[str, list[tuple[str, str]]] = {}
        self._unlinked: dict = {}
        # Which layer this one was copied from, as it was then, and what has
        # been set since.
        self._state = object()
        self._from: object = None
        self._recent: dict = {}

    @property
    def resource(self) -> str:
        """What the collection holds."""
        return self._base.resource

    @property
    def base(self) -> Mapping:
        """The collection the changes were made to."""
        return self._base.mapping

    def changed(self) -> Iterator[str]:
        """Yield the keys that differ from the base, removed ones included."""
        return iter(self._changes)

    def origin(self) -> Layer:
        """Return the collection as it was before the changes."""
        unchanged = Layer(self.resource)
        unchanged._base = self._base
        return unchanged

    # ── Mapping ───────────────────────────────────────────────────

    def __getitem__(self, key):
        value = self._changes.get(key, _MISSING) if self._changes else _MISSING
        if value is _MISSING:
            return self._base.mapping[key]
        if value is _GONE:
            raise KeyError(key)
        return value

    def get(self, key, default=None):
        value = self._changes.get(key, _MISSING) if self._changes else _MISSING
        if value is _MISSING:
            return self._base.mapping.get(key, default)
        return default if value is _GONE else value

    def __contains__(self, key) -> bool:
        value = self._changes.get(key, _MISSING) if self._changes else _MISSING
        if value is _MISSING:
            return key in self._base.mapping
        return value is not _GONE

    def __len__(self) -> int:
        return len(self._base.mapping) + self._growth

    def __iter__(self) -> Iterator:
        if not self._changes:
            return iter(self._base.mapping)
        return self._keys()

    def _keys(self) -> Iterator:
        changes, moved = self._changes, self._moved
        for key in self._base.mapping:
            value = changes.get(key, _MISSING)
            if value is _MISSING or (value is not _GONE and key not in moved):
                yield key
        for key, value in changes.items():
            if value is not _GONE and (key in self._added or key in moved):
                yield key

    def keys(self) -> KeysView:
        return self._base.mapping.keys() if not self._changes else KeysView(self)

    def items(self) -> ItemsView:
        return self._base.mapping.items() if not self._changes else _Items(self)

    def values(self) -> ValuesView:
        return self._base.mapping.values() if not self._changes else _Values(self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Mapping):
            return NotImplemented
        return len(self) == len(other) and dict(self.items()) == dict(other.items())

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return repr(dict(self.items()))

    # ── Changes ───────────────────────────────────────────────────

    def __setitem__(self, key, value) -> None:
        self._note(key)
        current = self._changes.get(key, _MISSING)
        if current is _MISSING:
            if key not in self._base.mapping:
                self._added.add(key)
                self._growth += 1
            self._changes[key] = value
        elif current is _GONE:
            # A dict puts a key that is added again at the end.
            del self._changes[key]
            self._moved.add(key)
            self._changes[key] = value
            self._growth += 1
        else:
            self._changes[key] = value

    def __delitem__(self, key) -> None:
        current = self._changes.get(key, _MISSING)
        if current is _GONE or (current is _MISSING and key not in self._base.mapping):
            raise KeyError(key)
        self._note(key)
        if key in self._added:
            del self._changes[key]
            self._added.discard(key)
        else:
            self._changes[key] = _GONE
            self._moved.discard(key)
        self._growth -= 1

    def _note(self, key) -> None:
        """Take note that a key is about to be set or removed."""
        self._state = object()
        self._recent[key] = self._unlinked[key] = None

    def copy(self) -> Layer:
        """Return a layer with the same contents, to be changed on its own.

        Copies the changes only. Once there are many of them over a plain dict,
        the copy starts from a new dict that includes them.
        """
        base = self._base.mapping
        if type(base) is dict and len(self._changes) > max(32, isqrt(len(base))):
            flat = Layer(self.resource, dict(self.items()))
            flat._base._index = self._carried_index()
            flat._from = self._state
            return flat
        copied = Layer.__new__(Layer)
        copied._base = self._base
        copied._changes = dict(self._changes)
        copied._added = set(self._added)
        copied._moved = set(self._moved)
        copied._growth = self._growth
        copied._linked = self._linked
        copied._links = self._links
        copied._unlinked = dict(self._unlinked)
        copied._state = object()
        copied._from = self._state
        copied._recent = {}
        return copied

    def set_since(self, other: Layer) -> Iterable[str] | None:
        """Return the keys set or removed since this was copied from another layer.

        ``None`` if it was not, or if the other has changed since.
        """
        return self._recent if self._from is other._state else None

    def _carried_index(self) -> dict | None:
        """Return the base's index of links as the changes leave it, if there is one.

        Lists in the base's index are shared, never changed: a list that
        changes is replaced.
        """
        old = self._base._index
        if old is None:
            return None
        index = dict(old)
        base = self._base.mapping
        for key, value in self._changes.items():
            before = base.get(key)
            if before is not None:
                for _, kind, other in outgoing(self.resource, before):
                    index[(kind, other)] = [entry for entry in index[(kind, other)] if entry[0] != key]
            if value is not _GONE:
                for name, kind, other in outgoing(self.resource, value):
                    index[(kind, other)] = [*index.get((kind, other), ()), (key, name)]
        return index

    def likely(self, pieces: Sequence[str] = ()) -> Iterator[str]:
        """Yield the IDs, in order, of the records that may have some text in them.

        Without storage that can look, those are all there are.

        Args:
            pieces: See ``StoredCollection.likely``.
        """
        base = self._base.mapping
        return self._with_changed(base.likely(pieces) if self._base.stored else sorted(base))

    def saying(self, words: Sequence[str]) -> Iterator[str]:
        """Yield the IDs, in order, of the records that may have some words in them.

        Args:
            words: See ``StoredCollection.saying``.
        """
        base = self._base.mapping
        return self._with_changed(base.saying(words) if self._base.stored else sorted(base))

    def near(self, starts: Sequence[str], most: int) -> Iterator[str]:
        """Yield the IDs, in order, of the records a new one may have much in common with.

        Without storage that can tell, those are all there are.

        Args:
            starts: See ``StoredCollection.near``.
            most: See ``StoredCollection.near``.
        """
        base = self._base.mapping
        return self._with_changed(base.near(starts, most) if self._base.stored else sorted(base))

    def _with_changed(self, found: Iterable[str]) -> Iterator[str]:
        """Yield IDs found in the base, and those of everything that has changed."""
        if not self._changes:
            yield from found
            return
        changed = sorted(key for key, value in self._changes.items() if value is not _GONE)
        yield from merge(changed, (key for key in found if key not in self._changes))

    def expect(self, identifier: str) -> None:
        """Say that a record is about to be read. It need not exist."""
        if self._base.stored:
            self._base.mapping.expect(identifier)

    # ── Links ─────────────────────────────────────────────────────

    def referrers(self, target: tuple[str, str]) -> list[tuple[str, str]]:
        """Return ``(ID, field)`` for each record here that links to ``target``.

        Args:
            target: The record linked to, as resource and ID.
        """
        changes = self._changes
        if not changes:
            return list(self._base.referrers(target))
        if self._unlinked:
            self._link()
        found = [
            (identifier, name) for identifier, name in self._base.referrers(target)
            if identifier not in changes
        ]
        found.extend(self._linked.get(target, ()))
        return found

    def _link(self) -> None:
        """Bring up to date what links where among the changes."""
        linked, links = dict(self._linked), dict(self._links)
        for identifier in self._unlinked:
            for target in links.pop(identifier, ()):
                linked[target] = [entry for entry in linked[target] if entry[0] != identifier]
            entity = self._changes.get(identifier, _GONE)
            if entity is _GONE:
                continue
            for name, kind, other in outgoing(self.resource, entity):
                linked[kind, other] = [*linked.get((kind, other), ()), (identifier, name)]
                links.setdefault(identifier, []).append((kind, other))
        self._linked, self._links, self._unlinked = linked, links, {}


class _Items(ItemsView):
    def __iter__(self):
        layer = self._mapping
        changes = layer._changes
        for key in layer:
            value = changes.get(key, _MISSING)
            yield key, (layer._base.mapping[key] if value is _MISSING else value)


class _Values(ValuesView):
    def __iter__(self):
        for _, value in _Items(self._mapping):
            yield value


__all__ = ["Layer", "StoredCollection"]


def may_differ(old: Mapping, new: Mapping) -> list:
    """Return the keys at which two collections can differ, each once.

    For a layer and a copy of it, as before and after a change to a graph,
    only those set since; for other layers over the same collection, those
    changed in either; otherwise every key of both, in the order they have
    there.

    Args:
        old: One collection.
        new: The other.
    """
    if isinstance(old, Layer) and isinstance(new, Layer):
        for one, other in ((new, old), (old, new)):
            if (recent := one.set_since(other)) is not None:
                return list(recent)
        if old._base is new._base:
            return list(dict.fromkeys([*old._changes, *new._changes]))
    return list(dict.fromkeys([*old, *new]))

