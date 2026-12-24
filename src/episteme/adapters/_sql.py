"""A graph and its log in a SQL database, read and written a few records at a time.

No row is ever overwritten. Each holds from one version of the record up to
another, so a session goes on seeing exactly the version it started from,
whatever others save meanwhile, and without keeping a transaction open.

Saves take turns. Each looks up what has been touched since the version it
started from, and if that includes anything the session has read, nothing is
written and the session starts again from the newer version. So sessions that
work on different parts of the record do not get in each other's way, and
those that do cannot miss it.

What an entity links to is kept in ``links`` as well as in the entity. The
links the graph mirrors at the other end (``links.BACKLINKS``) are stored only
there, so registering a hypothesis does not write to the assumptions it uses.

Findings and what is waiting to be done are kept in ``notes`` and brought up
to date by each save (``overview``), so that nobody has to go through
everything to find out where the project stands.

What differs from one database to another is in ``sqlite.py`` and
``postgres.py``.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
import copy
from dataclasses import astuple, dataclass, field
import json
import re
from typing import Any, Protocol

from ._agreement import baseline, disagreements
from .transaction_log import (
    HashChainedTransactionLog, chained, made_entry, mentioned, own_hash, parsed,
)
from ..epistemic._layers import may_differ
from ..epistemic.codec import COLLECTIONS, build_entity, entity_to_dict, written
from ..epistemic.errors import TransactionConflictError
from ..epistemic.graph import EpistemicGraph
from ..epistemic.history import GENESIS, graph_state
from ..epistemic.links import BACKLINKS, outgoing
from ..epistemic.naming import next_id, numbering
from ..epistemic.overview import CHECKS, Note, differences, notes
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import Finding

FORMAT = 1
"""Goes up when the tables change, so that older versions leave them alone."""

FOREVER = 2 ** 63 - 1
"""Where a row ends that holds still."""

SCHEMA = (
    """CREATE TABLE {s}head (
        format BIGINT NOT NULL, checks BIGINT NOT NULL, version BIGINT NOT NULL,
        sequence BIGINT NOT NULL, places BIGINT NOT NULL, logged BIGINT NOT NULL,
        hash {t} NOT NULL, counts {t} NOT NULL
    ){hot}""",
    """CREATE TABLE {s}records (
        ref {t} NOT NULL, added BIGINT NOT NULL, ended BIGINT NOT NULL, place BIGINT NOT NULL,
        body {t} NOT NULL, text {t} NOT NULL, PRIMARY KEY (ref, added)
    )""",
    """CREATE TABLE {s}links (
        target {t} NOT NULL, owner {t} NOT NULL, field {t} NOT NULL, added BIGINT NOT NULL,
        ended BIGINT NOT NULL, PRIMARY KEY (target, owner, field, added)
    ){keyed}""",
    """CREATE TABLE {s}touched (
        version BIGINT NOT NULL, ref {t} NOT NULL, PRIMARY KEY (version, ref)
    ){keyed}""",
    """CREATE TABLE {s}notes (
        name {t} NOT NULL, rank BIGINT NOT NULL, about {t} NOT NULL, text {t} NOT NULL,
        added BIGINT NOT NULL, ended BIGINT NOT NULL
    )""",
    "CREATE INDEX notes_in_order ON {s}notes (name, rank, about)",
    """CREATE TABLE {s}log (
        position BIGINT PRIMARY KEY, version BIGINT NOT NULL, entry {t} NOT NULL
    )""",
    """CREATE TABLE {s}counters (
        resource {t} PRIMARY KEY, start {t} NOT NULL, digits BIGINT NOT NULL, value BIGINT NOT NULL
    ){hot}""",
    """CREATE TABLE {s}mentions (
        identifier {t} NOT NULL, position BIGINT NOT NULL, PRIMARY KEY (identifier, position)
    ){keyed}""",
    f"INSERT INTO {{s}}head VALUES ({FORMAT}, {CHECKS}, 0, 0, 0, 0, '{GENESIS}', '{{{{}}}}')",
)
"""The tables. ``s`` is what goes before a name, ``t`` the type of text.

- ``head``: one row, with the latest version, and what the next one goes on from.
- ``records``: each entity as JSON, without the links the graph mirrors, and
  apart from that the text in it, in lower case, to search in.
- ``links``: which entity links to which, by which field.
- ``touched``: what each version changed. ``"~hypothesis/H-1"`` stands for
  what links to it, and ``"*"`` for more than is worth listing.
- ``notes``: the findings, and what is waiting to be done (``overview.Note``).
- ``log``: the log entries, as in ``transactions.jsonl``.
- ``mentions``: which log entries are about an ID.
- ``counters``: the last number given out for an ID, by resource.
"""

_HEAD = "SELECT checks, version, sequence, places, logged, hash, counts FROM {s}head"
_EVERYTHING = "*"
_MANY = 5_000
"""How many touched records to list one by one."""

_SHORT = 64
"""Up to how many linked records make a list that is likely to be gone through."""

_PAGE = 64
"""How many to fetch of a list that may be longer than anyone wants to see."""

_FEW = 1_000
"""Up to how many records with some words in them are looked up at once."""

_TURNS = 3
"""How often a save may be overtaken before it makes the others wait for it."""

_MIRRORED: dict[str, dict[tuple[str, str], str]] = {}
for _owner, _forward, _target, _backward in BACKLINKS:
    _MIRRORED.setdefault(_target, {})[(_owner, _forward)] = _backward

Query = tuple[str, Sequence[object]]
"""A statement with ``?`` for its parameters, and those parameters."""


class Reader(Protocol):
    """Something that answers queries."""

    def read(self, *queries: Query) -> list[list[tuple]]:
        """Run queries, in one trip to the database if it can, for their rows."""
        ...


class Writer(Reader, Protocol):
    """A transaction. Undone, unless it is finished."""

    def finish(self, *statements: tuple[str, Sequence[Sequence[object]]]) -> None:
        """Run each statement in turn, for each of its rows of parameters, and commit."""
        ...


class Database(Reader, Protocol):
    """What the adapters for the different databases provide."""

    name: str
    """What to call it in messages."""

    prefix: str
    """What goes before the name of a table."""

    def writing(self) -> AbstractContextManager[Writer]:
        """Start a transaction once no other is under way. Others wait for this one."""
        ...

    def change(self, query: Query) -> list[tuple]:
        """Run one statement in a transaction of its own, for the rows it returns.

        It need not wait for ``writing``. If the server crashes just after, it
        may be undone.
        """
        ...

    def among(self, column: str) -> str:
        """Return the condition that a column is one of the values of ``several``."""
        ...

    def several(self, values: Iterable[str]) -> object:
        """Return several values as one parameter."""
        ...


@dataclass(frozen=True)
class _Head:
    """What there is as of one version."""

    checks: int
    version: int
    sequence: int
    places: int
    logged: int
    hash: str
    counts: Mapping[str, int]

    @classmethod
    def of(cls, row: tuple) -> _Head:
        return cls(*map(int, row[:5]), row[5], json.loads(row[6]))

    def noted(self, name: str) -> int:
        """Return how many notes are on a list."""
        return self.counts.get(f"~{name}", 0)


@dataclass
class _Node:
    """An entity as stored, and what links to it.

    Attributes:
        place: Its place in the order of its collection.
        entity: The entity, or ``None`` if there is none.
        linked: ``(ID, field)`` of each record that links to it, by resource.
    """

    place: int = 0
    entity: Any = None
    linked: dict[str, list[tuple[str, str]]] = field(default_factory=dict)


_ABSENT = _Node()


class _Snapshot:
    """The record as of one version. Fetches what is asked for, and keeps it.

    Attributes:
        head: The version, and what goes with it.
        nodes: What has been fetched, by ref (``"hypothesis/H-1"``).
        read: The refs that have been asked for, with ``~`` before those of
            which it was asked what links to them.
        read_whole: The resources that have been gone through whole.
        newer: The same for a later version, once a save has found this one
            to be out of date.
    """

    def __init__(self, repository: SqlRepository, head: _Head, nodes: dict | None = None) -> None:
        self.repository = repository
        self.source: Reader = repository.database
        self.head = head
        self.nodes: dict[str, _Node] = {} if nodes is None else nodes
        self.whole: dict[str, list[str]] = {}
        self.read: set[str] = set()
        self.read_whole: set[str] = set()
        self.newer: _Snapshot | None = None
        self.unused: dict[str, list[str]] = {}
        self.handed_out: set[str] = set()
        self._expected: dict[str, None] = {}
        self._listed: dict[str, list[str]] = {}
        self._saying: dict[tuple[str, ...], dict[str, list[str]] | None] = {}

    # ── Reading ───────────────────────────────────────────────────

    def node(self, ref: str) -> _Node:
        """Return what is stored under a ref."""
        node = self.nodes.get(ref)
        if node is None:
            if ref.partition("/")[0] in self.whole:
                return _ABSENT
            self._fetch(ref)
            node = self.nodes[ref]
        return node

    def all_ids(self, resource: str) -> list[str]:
        """Return the IDs of a whole collection in order, having fetched it."""
        if resource not in self.whole:
            prefix, after = f"{resource}/", f"{resource}0"      # "0" comes after "/"
            version = self.head.version
            self.nodes.update(self._nodes(*self.source.read(
                (self.sql(
                    "SELECT ref, place, body FROM {s}records WHERE ref >= ? AND ref < ? "
                    "AND added <= ? AND ended > ? ORDER BY place"
                ), (prefix, after, version, version)),
                (self.sql(
                    "SELECT target, owner, field FROM {s}links WHERE target >= ? AND target < ? "
                    "AND added <= ? AND ended > ?"
                ), (prefix, after, version, version)),
            ), found := []))
            self.whole[resource] = [ref.partition("/")[2] for ref in found]
        return self.whole[resource]

    def likely(self, resource: str, pieces: Sequence[str]) -> Iterator[str]:
        """Yield the IDs of the records that have some pieces of JSON in them, in order."""
        return self._having(resource, "body", pieces)

    def saying(self, resource: str, words: Sequence[str]) -> Iterator[str]:
        """Yield the IDs of the records that have some words in their text, in order.

        One look finds them in all resources, unless there are many.
        """
        words = tuple(map(_storable, words))
        if words not in self._saying:
            having, texts = _containing("text", words)
            version, by_resource = self.head.version, {}
            [rows] = self.source.read((self.sql(
                f"SELECT ref FROM {{s}}records WHERE added <= ? AND ended > ?{having} LIMIT ?"
            ), (version, version, *texts, _FEW)))
            for ref, in sorted(rows):
                kind, _, identifier = ref.partition("/")
                by_resource.setdefault(kind, []).append(identifier)
            self._saying[words] = by_resource if len(rows) < _FEW else None
        if (found := self._saying[words]) is None:
            yield from self._having(resource, "text", words)
            return
        found = found.get(resource, [])
        for start in range(0, len(found), _PAGE):
            some = found[start:start + _PAGE]
            for identifier in some:
                self.expect(f"{resource}/{identifier}")
            yield from some

    def _having(self, resource: str, column: str, pieces: Sequence[str]) -> Iterator[str]:
        """Yield the IDs of the records that have some texts in a column, in order."""
        after, version, most = f"{resource}/", self.head.version, _PAGE
        having, texts = _containing(column, pieces)
        while True:
            [rows] = self.source.read((self.sql(
                "SELECT ref FROM {s}records WHERE ref > ? AND ref < ? AND added <= ? "
                f"AND ended > ?{having} ORDER BY ref LIMIT ?"
            ), (after, f"{resource}0", version, version, *texts, most)))
            for ref, in rows:
                self.expect(ref)
            for after, in rows:
                yield after.partition("/")[2]
            if len(rows) < most:
                return
            most = min(4 * most, _MANY)

    def _fetch(self, ref: str) -> None:
        """Fetch a record, and others that will be asked for next.

        Those are the ones it was told to expect. If this one was not among
        them, then also those that are listed with it in a record that has
        been fetched. That way, following links takes about as many trips to
        the database as there are steps, not as there are records.
        """
        others = () if ref in self._expected else self._listed.get(ref, ())
        wanted = dict.fromkeys((ref, *others))
        while self._expected and len(wanted) < _MANY:
            wanted[self._expected.popitem()[0]] = None
        wanted = [
            each for each in wanted
            if each not in self.nodes and each.partition("/")[0] not in self.whole
        ]
        refs, version = self.repository.database.several(wanted), self.head.version
        among = self.repository.database.among
        fetched = self._nodes(*self.source.read(
            (self.sql(
                f"SELECT ref, place, body FROM {{s}}records WHERE {among('ref')} "
                "AND added <= ? AND ended > ?"
            ), (refs, version, version)),
            (self.sql(
                f"SELECT target, owner, field FROM {{s}}links WHERE {among('target')} "
                "AND added <= ? AND ended > ?"
            ), (refs, version, version)),
        ))
        for each in wanted:
            self.nodes[each] = fetched.get(each, _ABSENT)
        for each, node in fetched.items():
            self._look_around(each, node)

    def expect(self, ref: str) -> None:
        """Take note that a record is about to be asked for."""
        if ref not in self.nodes:
            self._expected[ref] = None

    def _look_around(self, ref: str, node: _Node) -> None:
        """Take note of what a record links to, and of what links to it, by field."""
        lists: dict[tuple[str, str], list[str]] = {}
        if node.entity is not None:
            for name, kind, other in outgoing(ref.partition("/")[0], node.entity):
                lists.setdefault(("", name), []).append(f"{kind}/{other}")
        for owner, owners in node.linked.items():
            for owner_id, name in owners if len(owners) <= _SHORT else ():
                lists.setdefault((owner, name), []).append(f"{owner}/{owner_id}")
        for listed in lists.values():
            if 1 < len(listed) <= _SHORT:
                self._listed.update(dict.fromkeys(listed, listed))

    @staticmethod
    def _nodes(
        records: Iterable[tuple], links: Iterable[tuple], order: list[str] | None = None
    ) -> dict[str, _Node]:
        """Put together the rows of records and of the links to them."""
        linked: dict[str, dict[str, list[tuple[str, str]]]] = {}
        for target, owner, name in links:
            resource, _, identifier = owner.partition("/")
            linked.setdefault(target, {}).setdefault(resource, []).append((identifier, name))
        nodes = {}
        for ref, place, body in records:
            resource = ref.partition("/")[0]
            fields, to_it = json.loads(body), linked.pop(ref, {})
            for (owner, forward), backward in _MIRRORED.get(resource, {}).items():
                fields[backward] = [i for i, name in to_it.get(owner, ()) if name == forward]
            nodes[ref] = _Node(place, build_entity(resource, fields), to_it)
            if order is not None:
                order.append(ref)
        # A link can lead to where there is no record: a citation is stored as
        # one to an observation and one to an analysis.
        nodes.update((ref, _Node(linked=to_it)) for ref, to_it in linked.items())
        return nodes

    def sql(self, text: str) -> str:
        return text.format(s=self.repository.database.prefix)

    # ── Moving on ─────────────────────────────────────────────────

    def is_overtaken_by(self, touched: Iterable[str]) -> bool:
        """Whether any of what was touched since is something that was read."""
        return any(
            ref in self.read or ref == _EVERYTHING or ref.partition("/")[0] in self.read_whole
            for ref in touched
        )

    def moved_to(self, head: _Head, touched: Iterable[str]) -> _Snapshot:
        """Return a snapshot of a later version, handing over what still holds.

        This one can still be used. It fetches anew what it is asked for.

        Args:
            head: The later version.
            touched: The refs of what is different there.
        """
        nodes, whole = self.nodes, self.whole
        self.nodes, self.whole, self._expected, self._listed = {}, {}, {}, {}
        for ref in touched:
            if ref == _EVERYTHING:
                nodes, whole = {}, {}
                break
            nodes.pop(ref.removeprefix("~"), None)
            whole.pop(ref.removeprefix("~").partition("/")[0], None)
        newer = _Snapshot(self.repository, head, nodes)
        newer.whole = whole
        newer.unused, newer.handed_out = self.unused, self.handed_out
        return newer

    # ── Free IDs ──────────────────────────────────────────────────

    def next_id(self, resource: str, prefix: str, taken: Callable[[str], bool]) -> str:
        """Return an ID that no other session is given."""
        unused = self.unused.setdefault(resource, [])
        while True:
            while unused:
                if not taken(unused[0]):
                    return unused[0]
                unused.pop(0)
            unused.append(self.repository.reserve_id(resource, prefix))
            self.handed_out.add(f"{resource}/{unused[0]}")


class _Collection(Mapping):
    """One collection of a snapshot, as a ``StoredCollection``."""

    __slots__ = ("snapshot", "_resource")

    def __init__(self, snapshot: _Snapshot, resource: str) -> None:
        self.snapshot = snapshot
        self._resource = resource

    def __getitem__(self, key: str) -> object:
        entity = self.get(key)
        if entity is None:
            raise KeyError(key)
        return entity

    def get(self, key: str, default: object = None) -> object:
        ref = f"{self._resource}/{key}"
        self.snapshot.read.add(ref)
        entity = self.snapshot.node(ref).entity
        return default if entity is None else entity

    def __contains__(self, key: object) -> bool:
        return self.get(key) is not None  # type: ignore[arg-type]

    def __iter__(self) -> Iterator[str]:
        self.snapshot.read_whole.add(self._resource)
        return iter(self.snapshot.all_ids(self._resource))

    def __len__(self) -> int:
        """Return how many there are.

        Not taken note of as something the session has read. Otherwise any two
        that register something would get in each other's way.
        """
        return self.snapshot.head.counts.get(self._resource, 0)

    def likely(self, pieces: Sequence[str]) -> Iterator[str]:
        return self.snapshot.likely(self._resource, pieces)

    def saying(self, words: Sequence[str]) -> Iterator[str]:
        return self.snapshot.saying(self._resource, words)

    def expect(self, identifier: str) -> None:
        self.snapshot.expect(f"{self._resource}/{identifier}")

    def referrers(self, target: tuple[str, str]) -> list[tuple[str, str]]:
        ref = "/".join(target)
        self.snapshot.read.add(f"~{ref}")
        return self.snapshot.node(ref).linked.get(self._resource, [])

    def next_id(self, prefix: str, taken: Callable[[str], bool]) -> str:
        return self.snapshot.next_id(self._resource, prefix, taken)


class _Notes:
    """The notes on a snapshot, as an ``Overview``."""

    def __init__(self, snapshot: _Snapshot) -> None:
        self._snapshot = snapshot

    def count(self, name: str) -> int:
        return self._snapshot.head.noted(name)

    def first(self, name: str, most: int | None = None) -> list[Note]:
        snapshot, version = self._snapshot, self._snapshot.head.version
        [rows] = snapshot.source.read((snapshot.sql(
            "SELECT name, rank, about, text FROM {s}notes WHERE name = ? AND added <= ? "
            "AND ended > ? ORDER BY rank, about, text LIMIT ?"
        ), (name, version, version, FOREVER if most is None else most)))
        return [Note(*row) for row in rows]


# ── The repository ────────────────────────────────────────────────


class SqlRepository:
    """A ``GraphRepository`` that keeps the graph and its log in a database.

    Args:
        database: The database.
    """

    def __init__(self, database: Database) -> None:
        self.database = database
        self._log = SqlTransactionLog(self)

    @property
    def log(self) -> SqlTransactionLog:
        """The log that each transaction adds to."""
        return self._log

    def load(self) -> EpistemicGraph:
        """Return the graph as it is stored now. Its records are fetched as needed."""
        return self._graph(_Snapshot(self, self.head()))

    def save(self, graph: EpistemicGraphPort) -> None:
        """Store a graph, whatever is there now, and log nothing."""
        with self.database.writing() as writer:
            self._replace(writer, graph)

    def contents(self) -> tuple[EpistemicGraph, Iterable[str]]:
        """Return the graph and the lines of its log, as of the same moment."""
        graph = self.load()
        return graph, SqlTransactionLog(self, upto=self._snapshot(graph).head.logged).lines()

    def fill(self, graph: EpistemicGraphPort, lines: Iterable[str]) -> None:
        """Take over the ``contents`` of another repository, as they are.

        Raises:
            ValueError: If there is a record here already.
        """
        with self.database.writing() as writer:
            head = self.head(writer)
            if head.logged or any(head.counts.values()):
                raise ValueError(f"There is a record in {self.database.name} already")
            self._replace(writer, graph, lines)

    def _replace(
        self, writer: Writer, graph: EpistemicGraphPort, lines: Iterable[str] = ()
    ) -> None:
        snapshot = _Snapshot(self, self.head(writer))
        snapshot.source = writer
        work = _Work(self, snapshot, snapshot.head)
        version = max(snapshot.head.version, graph.version - 1)
        work.store(self._graph(snapshot), graph, (), version, lines)
        work.note_all(graph)
        writer.finish(*work.statements())

    @contextmanager
    def transaction(self, since: EpistemicGraphPort | None = None) -> Iterator[_Transaction]:
        """Change what is stored, unless what it was made from has changed.

        Args:
            since: The graph this session has been working from. It is taken to
                hold still, until a save finds out that it does not.

        Yields:
            _Transaction: The stored graph, and where to put its successor.

        Raises:
            TransactionConflictError: When it ends, if another session has
                changed something this one has read.
        """
        snapshot, overtaken = self._snapshot(since), 0
        if snapshot is None:
            since = self.load()
            snapshot = self._snapshot(since)
        if snapshot.head.checks < CHECKS:
            self._note_anew()
        while snapshot.newer is not None:
            snapshot, since, overtaken = snapshot.newer, None, overtaken + 1

        with ExitStack() as turn:
            writer = None
            if overtaken >= _TURNS:
                writer = turn.enter_context(self.database.writing())
                head, touched = self._changed_since(writer, snapshot)
                snapshot, since = snapshot.moved_to(head, touched), None
                snapshot.source = writer
            graph = self._graph(snapshot) if since is None else since
            transaction = _Transaction(graph)
            try:
                yield transaction
            finally:
                snapshot.source = self.database
            if transaction.written is None:
                return
            # Before it is this session's turn, since it takes a while. What
            # it depends on counts as read, so it holds unless that changes.
            notes = differences(graph, transaction.written[0])
            touched = []
            if writer is None:
                writer = turn.enter_context(self.database.writing())
                head, touched = self._changed_since(writer, snapshot)
                if snapshot.is_overtaken_by(touched):
                    snapshot.newer = snapshot.moved_to(head, touched)
                    raise TransactionConflictError("Another session changed what this one read")
            if head.checks > CHECKS:
                raise OSError(
                    f"{self.database.name} is in use with a newer version of Episteme, which "
                    "checks more: update this one to make changes"
                )
            work = _Work(self, snapshot, head)
            work.store(graph, *transaction.written, head.version)
            work.note(*notes)
            writer.finish(*work.statements())
        transaction.graph = self._graph(work.result(touched))

    def check(self) -> list[Finding]:
        """Report whether the log was altered, or does not lead to the graph."""
        graph = self.load()
        stored = graph_state(graph)
        # Up to there only: others may have saved since the graph was read.
        log = SqlTransactionLog(self, upto=self._snapshot(graph).head.logged)
        return log.verify() + disagreements(
            log.entries(), stored, graph_name=self.database.name, log_name=log.name,
            advice="It was changed outside Episteme: accept or undo it with 'episteme reconcile'",
        )

    # ── For what it is made of ────────────────────────────────────

    def head(self, reader: Reader | None = None) -> _Head:
        """Return the latest version. It stays the latest for whoever is writing."""
        [[row]] = (reader or self.database).read((_HEAD.format(s=self.database.prefix), ()))
        return _Head.of(row)

    def _note_anew(self) -> None:
        """Make the notes again, for a version of Episteme that has other checks."""
        with self.database.writing() as writer:
            snapshot = _Snapshot(self, self.head(writer))
            if snapshot.head.checks >= CHECKS:
                return      # someone else was first
            snapshot.source = writer
            work = _Work(self, snapshot, snapshot.head)
            graph = self._graph(snapshot)
            work.store(graph, graph, (), snapshot.head.version)
            work.note_all(graph)
            writer.finish(*work.statements())

    def reserve_id(self, resource: str, prefix: str) -> str:
        """Count on from the last number given out, in a transaction of its own."""
        s = self.database.prefix
        count = (
            f"UPDATE {s}counters SET value = value + 1 WHERE resource = ? "
            "RETURNING start, digits, value", (resource,),
        )
        rows = self.database.change(count)
        if not rows:
            with self.database.writing() as writer:
                [taken] = writer.read((
                    f"SELECT ref FROM {s}records WHERE ref >= ? AND ref < ? AND ended = ?",
                    (f"{resource}/", f"{resource}0", FOREVER),
                ))
                start, number = numbering(next_id((r.partition("/")[2] for r, in taken), prefix))
                writer.finish((
                    f"INSERT INTO {s}counters VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    [(resource, start, len(number), int(number) - 1)],
                ))
            rows = self.database.change(count)
        [(start, digits, value)] = rows
        return f"{start}{value:0{digits}d}"

    # ── Private helpers ───────────────────────────────────────────

    def _graph(self, snapshot: _Snapshot) -> EpistemicGraph:
        graph = EpistemicGraph(version=snapshot.head.version, **{
            attr: _Collection(snapshot, resource) for resource, attr in COLLECTIONS.items()
        })
        graph.last_sequence = snapshot.head.sequence
        if snapshot.head.checks >= CHECKS:
            graph.overview = _Notes(snapshot)
        return graph

    def _snapshot(self, graph: EpistemicGraphPort | None) -> _Snapshot | None:
        """Return the snapshot that a graph was made from, if it is one of ours."""
        base = getattr(getattr(graph, "hypotheses", None), "base", None)
        ours = isinstance(base, _Collection) and base.snapshot.repository is self
        return base.snapshot if ours else None

    def _changed_since(self, writer: Writer, snapshot: _Snapshot) -> tuple[_Head, list[str]]:
        """Return the latest version, and what it differs in from a snapshot."""
        s, then = self.database.prefix, snapshot.head
        [row], touched, last = writer.read(
            (_HEAD.format(s=s), ()),
            (f"SELECT ref FROM {s}touched WHERE version > ? LIMIT ?", (then.version, _MANY + 1)),
            (f"SELECT entry FROM {s}log WHERE position = ?", (then.logged,)),
        )
        # The database may have been set back to a backup, and have gone on
        # from there with other versions by the same numbers.
        still_there = not then.logged or (
            last and own_hash(last[0][0], parsed(last[0][0])) == then.hash
        )
        if len(touched) > _MANY or not still_there:
            return _Head.of(row), [_EVERYTHING]
        return _Head.of(row), [ref for ref, in touched]


class _Transaction:
    """What one transaction starts from, and what it is to write."""

    def __init__(self, graph: EpistemicGraphPort) -> None:
        self.graph = graph
        self.written: tuple[EpistemicGraphPort, Iterable[Mapping[str, object]]] | None = None

    def write(
        self, graph: EpistemicGraphPort, entries: Iterable[Mapping[str, object]] = ()
    ) -> None:
        self.written = (graph, entries)


class _Work:
    """Works out the rows that turn one version into the next.

    Args:
        repository: Where they are to go.
        snapshot: The version the session started from.
        head: The latest one. What the session has read is the same in both.
    """

    def __init__(self, repository: SqlRepository, snapshot: _Snapshot, head: _Head) -> None:
        self._repository = repository
        self._snapshot = snapshot
        self._head = head
        # Others may have registered something since. What this session has
        # registered comes after that, since that is when it is stored.
        self._known, self._later = snapshot.head.sequence, head.sequence - snapshot.head.sequence
        self._places = head.places
        self._counts = dict(head.counts)
        self._records: dict[str, _Node | None] = {}
        self._bodies: list[tuple[str, int, str, str]] = []
        self._replaced: list[str] = []
        self._linked: list[tuple[str, str, str]] = []
        self._unlinked: list[tuple[str, str, str]] = []
        self._logged: list[str] = []
        self._mentioned: list[tuple[str, int]] = []
        self._noted: list[Note] = []
        self._unnoted: list[Note] | None = []
        self._numbers: dict[tuple[str, str], int] = {}
        self._new = head

    def store(
        self, before: EpistemicGraphPort, after: EpistemicGraphPort,
        entries: Iterable[Mapping[str, object]], version: int, lines: Iterable[str] = (),
    ) -> None:
        """Work out the rows.

        Args:
            before: The graph the session started from.
            after: The graph to store.
            entries: The log entries to add.
            version: The version that the new one comes after.
            lines: Lines of another log to add as they are.
        """
        for resource, attr in COLLECTIONS.items():
            old, new = getattr(before, attr), getattr(after, attr)
            if old is new:
                continue
            for identifier in may_differ(old, new):
                was, now = old.get(identifier), new.get(identifier)
                if was is not now and was != now:
                    self._record(resource, identifier, was, self._in_sequence(now))

        previous = self._head.hash
        entries = list(entries)
        if entries and not self._head.logged and any(self._head.counts.values()):
            entries.insert(0, baseline(before, entries[0]))
        for given in entries:
            entry = chained(made_entry(**{**given, "changes": self._changes(given)}), previous)
            previous = entry["entry_hash"]
            self._log(json.dumps(entry), entry)
        for line in lines:
            entry = parsed(line)
            previous = own_hash(line, entry)
            self._log(line, entry or {})

        self._new = _Head(
            checks=CHECKS,
            version=version + 1,
            sequence=max(self._head.sequence, after.last_sequence + self._later),
            places=self._places,
            logged=self._head.logged + len(self._logged),
            hash=previous,
            counts=self._counts,
        )

    def note(self, gone: Iterable[Note], new: Iterable[Note]) -> None:
        """Work out the rows for notes that no longer hold, and for new ones."""
        self._unnoted, self._noted = list(gone), list(new)
        for some, by in ((self._unnoted, -1), (self._noted, 1)):
            for each in some:
                self._counts[f"~{each.name}"] = self._counts.get(f"~{each.name}", 0) + by

    def note_all(self, graph: EpistemicGraphPort) -> None:
        """Work out the rows for all the notes on a graph, instead of those there are."""
        for name in [name for name in self._counts if name.startswith("~")]:
            del self._counts[name]
        self.note((), notes(graph))
        self._unnoted = None

    def _log(self, line: str, entry: Mapping[str, object]) -> None:
        position = self._head.logged + len(self._logged) + 1
        self._logged.append(line)
        if entry:
            self._mentioned.extend((identifier, position) for identifier in mentioned(entry))

    def _record(self, resource: str, identifier: str, was: object, now: object) -> None:
        ref = f"{resource}/{identifier}"
        place = self._snapshot.node(ref).place
        if was is None:
            self._places += 1
            place = self._places
            number = numbering(identifier)
            if number and ref not in self._snapshot.handed_out:
                key = (resource, number[0])
                self._numbers[key] = max(self._numbers.get(key, 0), int(number[1]))
        self._counts[resource] = (
            self._counts.get(resource, 0) + (now is not None) - (was is not None)
        )
        body = None if now is None else _body(resource, now)
        if was is None or body != _body(resource, was):
            if was is not None:
                self._replaced.append(ref)
            if body is not None:
                self._bodies.append((ref, place, body, _text(resource, now)))
        self._records[ref] = None if now is None else _Node(place, now)

        old, new = (
            {} if entity is None else dict.fromkeys(
                (f"{kind}/{other}", ref, name) for name, kind, other in outgoing(resource, entity)
            ) for entity in (was, now)
        )
        self._linked.extend(link for link in new if link not in old)
        self._unlinked.extend(link for link in old if link not in new)

    def _in_sequence(self, entity: Any) -> Any:
        """Put a new record behind those that others have registered meanwhile."""
        place = getattr(entity, "sequence", None)
        if not self._later or place is None or place <= self._known:
            return entity
        entity = copy.copy(entity)
        entity.sequence = place + self._later
        return entity

    def _changes(self, entry: Mapping[str, object]) -> object:
        """Say the same places in the log."""
        changes = entry.get("changes")
        if not self._later or not isinstance(changes, Mapping):
            return changes
        return {
            key: change if isinstance(change, Mapping) else [
                {**side, "sequence": side["sequence"] + self._later}
                if side and (side.get("sequence") or 0) > self._known else side
                for side in change
            ] for key, change in changes.items()
        }

    def touched(self) -> list[str]:
        """Return the refs of what is different in the new version."""
        links = {target for target, _, _ in (*self._linked, *self._unlinked)}
        return [*self._records, *(f"~{target}" for target in sorted(links))]

    def statements(self) -> list[tuple[str, list[tuple]]]:
        """Return the statements that store the new version."""
        new, touched = self._new, self.touched()
        if len(touched) > _MANY:
            touched = [_EVERYTHING]
        version = new.version
        statements: list[tuple[str, list[tuple]]] = [
            ("UPDATE {s}records SET ended = ? WHERE ref = ? AND ended = ?",
             [(version, ref, FOREVER) for ref in self._replaced]),
            ("UPDATE {s}links SET ended = ? WHERE target = ? AND owner = ? AND field = ? AND ended = ?",
             [(version, *link, FOREVER) for link in self._unlinked]),
            ("INSERT INTO {s}records (ref, place, body, text, added, ended) "
             "VALUES (?, ?, ?, ?, ?, ?)",
             [(*body, version, FOREVER) for body in self._bodies]),
            ("INSERT INTO {s}links (target, owner, field, added, ended) VALUES (?, ?, ?, ?, ?)",
             [(*link, version, FOREVER) for link in self._linked]),
            ("INSERT INTO {s}touched (version, ref) VALUES (?, ?)",
             [(version, ref) for ref in touched]),
            ("UPDATE {s}notes SET ended = ? WHERE ended = ?",
             [(version, FOREVER)] if self._unnoted is None else []),
            ("UPDATE {s}notes SET ended = ? WHERE name = ? AND rank = ? AND about = ? AND text = ? "
             "AND ended = ?",
             [(version, *astuple(note), FOREVER) for note in self._unnoted or ()]),
            ("INSERT INTO {s}notes (name, rank, about, text, added, ended) VALUES (?, ?, ?, ?, ?, ?)",
             [(*astuple(note), version, FOREVER) for note in self._noted]),
            ("INSERT INTO {s}log (position, version, entry) VALUES (?, ?, ?)",
             [(self._head.logged + n, version, entry) for n, entry in enumerate(self._logged, 1)]),
            ("INSERT INTO {s}mentions (identifier, position) VALUES (?, ?)", self._mentioned),
            ("UPDATE {s}counters SET value = ? WHERE resource = ? AND start = ? AND value < ?",
             [(number, *key, number) for key, number in self._numbers.items()]),
            ("UPDATE {s}head SET checks = ?, version = ?, sequence = ?, places = ?, logged = ?, "
             "hash = ?, counts = ?",
             [(new.checks, version, new.sequence, new.places, new.logged, new.hash,
               json.dumps(new.counts))]),
        ]
        prefix = self._repository.database.prefix
        return [(sql.format(s=prefix), rows) for sql, rows in statements if rows]

    def result(self, touched: Iterable[str]) -> _Snapshot:
        """Return a snapshot of the new version, which already has what is new.

        Args:
            touched: What others have changed since the session started.
        """
        snapshot = self._snapshot.moved_to(self._new, touched)
        for ref, node in self._records.items():
            resource, _, identifier = ref.partition("/")
            known = snapshot.nodes.pop(ref, None)
            if node is None:
                snapshot.whole.pop(resource, None)
                continue
            if resource in snapshot.whole and (known is None or known.entity is None):
                snapshot.whole[resource].append(identifier)
            node.linked = {} if known is None else dict(known.linked)
            snapshot.nodes[ref] = node
        for links, added in ((self._unlinked, False), (self._linked, True)):
            for target, owner, name in links:
                node = snapshot.nodes.get(target)
                if node is None and target.partition("/")[0] not in snapshot.whole:
                    continue    # to be fetched if it is asked for
                if node is None or node is _ABSENT:
                    node = snapshot.nodes[target] = _Node()
                resource, _, identifier = owner.partition("/")
                others = [
                    link for link in node.linked.get(resource, ()) if link != (identifier, name)
                ]
                node.linked[resource] = [*others, (identifier, name)] if added else others
        return snapshot


def _containing(column: str, pieces: Sequence[str]) -> tuple[str, list[str]]:
    """Return the condition that a column has some texts in it, and its parameters.

    Leaves out what a database might find too long to look for, so there can
    be more that meets it.
    """
    patterns = [
        "%" + re.sub("([!%_])", r"!\1", piece[:200]) + "%" for piece in pieces[:20]
    ]
    return f" AND {column} LIKE ? ESCAPE '!'" * len(patterns), patterns


def _storable(text: str) -> str:
    """Replace what a text column cannot hold. (JSON writes it as codes.)"""
    return text.replace("\0", " ").encode("utf-8", "replace").decode()


def _text(resource: str, entity: object) -> str:
    """Return what someone wrote in an entity, as it is stored to search in."""
    return _storable("\n".join(written(resource, entity_to_dict(entity)).values()).lower())


def _body(resource: str, entity: object) -> str:
    """Return an entity as it is stored: what it holds, without mirrored links."""
    mirrored = _MIRRORED.get(resource, {}).values()
    return json.dumps({
        name: value for name, value in entity_to_dict(entity).items()
        if name not in mirrored and value is not None and value != [] and value != {}
    })


# ── The log ───────────────────────────────────────────────────────


class SqlTransactionLog(HashChainedTransactionLog):
    """The log of a ``SqlRepository``, chained as the one in a file is.

    Args:
        repository: The repository.
        upto: Read only this many entries. Without it, all there are.
    """

    def __init__(self, repository: SqlRepository, upto: int | None = None) -> None:
        self._repository = repository
        self._upto = FOREVER if upto is None else upto

    @property
    def name(self) -> str:
        """What to call it in messages."""
        return f"{self._repository.database.name} log"

    def _lines(self) -> Iterator[tuple[int, str, dict[str, object] | None]]:
        database, last = self._repository.database, 0
        while True:
            [rows] = database.read((
                f"SELECT position, entry FROM {database.prefix}log "
                "WHERE position > ? AND position <= ? ORDER BY position LIMIT ?",
                (last, self._upto, _MANY),
            ))
            for last, line in rows:
                yield last, line, parsed(line)
            if len(rows) < _MANY:
                return

    def latest(
        self, identifier: str | None = None, agent_id: str | None = None
    ) -> Iterator[dict[str, object]]:
        database, before, most = self._repository.database, self._upto, _PAGE
        having, values = "", []
        if identifier is not None:
            having += (
                f" AND position IN (SELECT position FROM {database.prefix}mentions "
                "WHERE identifier = ?)"
            )
            values.append(identifier)
        if agent_id is not None:
            by_agent, patterns = _containing("entry", [json.dumps(agent_id)])
            having += by_agent
            values += patterns
        while True:
            [rows] = database.read((
                f"SELECT position, entry FROM {database.prefix}log WHERE position <= ?{having} "
                "ORDER BY position DESC LIMIT ?", (before, *values, most),
            ))
            yield from (entry for _, line in rows if (entry := parsed(line)) is not None)
            if len(rows) < most:
                return
            before, most = rows[-1][0] - 1, min(4 * most, _MANY)

    def _last_line(self) -> str:
        database = self._repository.database
        [rows] = database.read((
            f"SELECT entry FROM {database.prefix}log ORDER BY position DESC LIMIT 1", (),
        ))
        return rows[0][0] if rows else ""

    def _write(self, entry: dict[str, object]) -> None:
        database = self._repository.database
        with database.writing() as writer:
            head = self._repository.head(writer)
            entry = chained(entry, head.hash)
            position = head.logged + 1
            writer.finish(
                (f"INSERT INTO {database.prefix}log (position, version, entry) VALUES (?, ?, ?)",
                 [(position, head.version, json.dumps(entry))]),
                (f"INSERT INTO {database.prefix}mentions (identifier, position) VALUES (?, ?)",
                 [(identifier, position) for identifier in mentioned(entry)]),
                (f"UPDATE {database.prefix}head SET logged = ?, hash = ?",
                 [(position, entry["entry_hash"])]),
            )


__all__ = ["Database", "FORMAT", "Reader", "SCHEMA", "SqlRepository", "SqlTransactionLog", "Writer"]
