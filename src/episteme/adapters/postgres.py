"""Keeps a graph and its log in a PostgreSQL database.

For records that many sessions work on at once, from any number of computers.
Needs ``psycopg``, which comes with ``pip install 'episteme-research[postgres]'``.

A connection is only held while something is read or saved, which takes a few
milliseconds. So thousands of sessions can make do with the connections that a
server allows, and a pooler such as PgBouncer can share out fewer still:
nothing here depends on getting the same one again.
"""
from __future__ import annotations

import atexit
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
import os
import random
import re
import threading
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus

from ._sql import FORMAT, SCHEMA, Query, SqlRepository

DEFAULT_SCHEMA = "episteme"

_WAIT = 60
"""How many seconds to wait for others to finish, or for a free connection."""

_IDLE = 0.5
"""How many seconds to keep a connection that is not in use.

Enough for the next step of the same operation. What an agent does next comes
much later, and until then others may need the connection.
"""

_MOST = 8
"""How many connections one process uses at a time."""

_MANY = 500
"""From how many rows on to copy them instead of inserting them."""

_FULL = re.compile("too many|connection slots|no more connections|starting up")


class PostgresRepository(SqlRepository):
    """A ``GraphRepository`` in a PostgreSQL database.

    Args:
        url: Which one, as ``postgresql://user:password@host/database``, with
            any options that libpq knows. ``?schema=NAME`` keeps the record in
            a schema other than ``episteme``, so that a database can hold more
            than one. The schema and its tables are created if there are none.

    Raises:
        ValueError: If the URL makes no sense.
        OSError: If the database cannot be reached, or is not usable.
    """

    def __init__(self, url: str) -> None:
        super().__init__(_PostgresDatabase(url))


class _PostgresDatabase:
    def __init__(self, url: str) -> None:
        parts = urlsplit(url)
        options = parse_qsl(parts.query, keep_blank_values=True)
        schema = dict(options).get("schema") or DEFAULT_SCHEMA
        if not re.fullmatch(r"[\w-]{1,63}", schema, re.ASCII):
            raise ValueError(f"storage: a schema cannot be called {schema!r}")
        rest = urlencode([each for each in options if each[0] != "schema"], quote_via=quote)
        try:
            settings = conninfo_to_dict(urlunsplit(parts._replace(query=rest)))
        except psycopg.Error as exc:
            raise ValueError(f"storage: {exc}") from exc
        self.name = f"{settings.get('dbname', 'PostgreSQL')} ({schema})"
        self.prefix = f'"{schema}".'
        self._schema = schema
        self._connections = _Connections.to(settings)
        if schema not in self._connections.checked:
            with self._errors():
                self._check_tables()
            self._connections.checked.add(schema)

    def read(self, *queries: Query) -> list[list[tuple]]:
        with self._errors():
            connection, rows = self._connections.start(queries)
            self._connections.take_back(connection)
            return rows

    def change(self, query: Query) -> list[tuple]:
        # Should the connection be lost, it may be done twice. That is fine
        # for what this is for: giving out numbers.
        [_, _, rows, _] = self.read(_BEGIN, _FLUSH_LATER, query, _COMMIT)
        return rows

    @contextmanager
    def writing(self) -> Iterator[_PostgresWriter]:
        writer = _PostgresWriter(self._connections, self._take_turn())
        with self._errors():
            try:
                yield writer
            finally:
                writer.close()

    def among(self, column: str) -> str:
        return f"{column} = ANY(?)"

    def several(self, values: Iterable[str]) -> list[str]:
        return list(values)

    def _take_turn(self) -> list[Query]:
        """Return what to start a transaction with, so that it is the only one.

        A lock on the table would have to wait for its upkeep, and one on its
        row does not let sessions through in the order they came. It is let go
        of at the end of the transaction, whatever happens to the session.
        """
        return [
            _BEGIN,
            _FLUSH_LATER,
            (f"SET LOCAL lock_timeout = '{_WAIT}s'", ()),
            (f"SET LOCAL idle_in_transaction_session_timeout = '{_WAIT}s'", ()),
            (f"SELECT pg_advisory_xact_lock('{self.prefix}head'::regclass::bigint)", ()),
        ]

    @contextmanager
    def _errors(self) -> Iterator[None]:
        try:
            yield
        except psycopg.Error as exc:
            raise OSError(f"{self.name}: {exc}") from exc

    def _check_tables(self) -> None:
        """Make sure that the schema holds a record, creating the tables if it is empty."""
        there = (
            "SELECT tablename FROM pg_tables WHERE schemaname = ? "
            "AND tablename IN ('head', 'records', 'log')", (self._schema,),
        )
        if ("head",) not in self.read(there)[0]:
            # The same lock for every schema: they are not created often.
            lock = ("SELECT pg_advisory_xact_lock(hashtext('episteme'))", ())
            with _PostgresWriter(self._connections, [_BEGIN, lock]) as writer:
                [tables, schema] = writer.read(
                    there, ("SELECT 1 FROM pg_namespace WHERE nspname = ?", (self._schema,)),
                )
                if ("head",) not in tables:      # nobody else was first
                    if tables:
                        raise OSError(
                            f"{self.name} has tables of something else: choose another ?schema="
                        )
                    self._create_tables(writer, new_schema=not schema)
        [[(stored,)]] = self.read((f"SELECT format FROM {self.prefix}head", ()))
        if stored > FORMAT:
            raise OSError(f"{self.name} is from a newer version of Episteme: update it")

    def _create_tables(self, writer: _PostgresWriter, *, new_schema: bool) -> None:
        # Not IF NOT EXISTS, which takes the right to create one even if it does.
        create = [f'CREATE SCHEMA "{self._schema}"'] if new_schema else []
        # Compared byte by byte, so that the refs of a resource are next to
        # each other in any language.
        create += (statement.format(
            s=self.prefix, t='TEXT COLLATE "C"', hot=" WITH (fillfactor = 10)", keyed="",
        ) for statement in SCHEMA)
        writer.finish(*((statement, [()]) for statement in create))


_BEGIN: Query = ("BEGIN ISOLATION LEVEL READ COMMITTED", ())
_COMMIT: Query = ("COMMIT", ())

_FLUSH_LATER: Query = ("SET LOCAL synchronous_commit = off", ())
"""Let the others go on before the disk has caught up with this transaction."""

_FLUSH: list[Query] = [
    _BEGIN, ("SELECT pg_logical_emit_message(true, 'episteme', '')", ()), _COMMIT,
]
"""Wait for the disk to catch up with everything up to here.

A transaction that writes a note to the server's own log, and so has to wait
for it to be on disk, along with all that came before it. Many sessions can
wait for the same write, and none makes the others wait. A save that depends
on another comes after it there, so a crash cannot leave one without the other.
"""


class _PostgresWriter:
    """A transaction, which starts together with the first query.

    Args:
        connections: Where to get a connection.
        start: What to start it with.
    """

    def __init__(self, connections: _Connections, start: list[Query]) -> None:
        self._connections = connections
        self._start = start
        self._connection: psycopg.Connection | None = None

    def __enter__(self) -> _PostgresWriter:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Undo what is not finished."""
        if self._connection is not None:
            self._connections.take_back(self._connection)
            self._connection = None

    def read(self, *queries: Query) -> list[list[tuple]]:
        if self._connection is not None:
            return _run(self._connection, queries)
        self._connection, rows = self._connections.start([*self._start, *queries])
        return rows[len(self._start):]

    def finish(self, *statements: tuple[str, Sequence[Sequence[object]]]) -> None:
        if self._connection is None:
            self.read()
        few: list[Query] = []
        try:
            for text, rows in statements:
                if len(rows) < _MANY:
                    few.extend((text, row) for row in rows)
                else:       # after those that come before it
                    _run(self._connection, few)
                    few = []
                    self._write_many(text, rows)
            _run(self._connection, [*few, _COMMIT, *_FLUSH])
        except psycopg.OperationalError as exc:
            if not self._connection.closed:
                raise
            raise OSError(
                "The connection was lost while saving. Look whether it was saved before "
                f"you do it again: {exc}"
            ) from exc

    def _write_many(self, text: str, rows: Sequence[Sequence[object]]) -> None:
        table = re.match(r"INSERT INTO (\S+) (\(.*\)) VALUES", text)
        with self._connection.cursor() as cursor:
            if not table:
                cursor.executemany(_translated(text), rows)
                return
            with cursor.copy(f"COPY {table[1]} {table[2]} FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(row)
            # Or the next queries would be planned as if it were still empty.
            cursor.execute(f"ANALYZE {table[1]}")


def _run(connection: psycopg.Connection, queries: Sequence[Query]) -> list[list[tuple]]:
    """Run queries in one trip to the server, and return the rows of each."""
    with connection.pipeline():
        cursors = [connection.execute(_translated(text), values) for text, values in queries]
    return [cursor.fetchall() if cursor.description else [] for cursor in cursors]


def _translated(text: str) -> str:
    return text.replace("?", "%s")


# ── Connections ───────────────────────────────────────────────────


class _Connections:
    """The connections of this process to one database.

    One that is no longer in use is kept for a moment, since an operation
    takes several trips.

    Attributes:
        checked: The schemas that are known to hold the tables.
    """

    _all: dict[tuple, _Connections] = {}

    def __init__(self, settings: dict[str, object]) -> None:
        self._settings = {
            "connect_timeout": 10, "fallback_application_name": "episteme", **settings,
        }
        self._lock = threading.Lock()
        self._free = threading.Semaphore(_MOST)
        self._mine = threading.local()
        self._idle: list[tuple[float, psycopg.Connection]] = []
        self._closing: threading.Timer | None = None
        self.checked: set[str] = set()

    @classmethod
    def to(cls, settings: dict[str, object]) -> _Connections:
        """Return those to one database. A forked process gets its own."""
        key = (os.getpid(), *sorted(settings.items()))
        return cls._all.setdefault(key, cls(settings))

    def start(self, queries: Sequence[Query]) -> tuple[psycopg.Connection, list[list[tuple]]]:
        """Run queries, and return the connection along with their rows.

        If it turns out that the server has closed the connection since it was
        last used, they are run on another one. So they must not mind being
        run twice.

        Returns:
            tuple: The connection, for more, until ``take_back``. And the rows.
        """
        while True:
            connection, is_new = self._lend()
            try:
                return connection, _run(connection, queries)
            except BaseException as exc:
                self.take_back(connection)
                if is_new or not connection.closed or not isinstance(exc, psycopg.Error):
                    raise

    def _lend(self) -> tuple[psycopg.Connection, bool]:
        """Return a connection, and whether it is new."""
        # A thread that has one already must not wait for another. Those who
        # have the rest may be waiting for what it is doing.
        lent = getattr(self._mine, "lent", 0)
        if not lent:
            self._free.acquire()
        self._mine.lent = lent + 1
        try:
            with self._lock:
                old = self._idle.pop()[1] if self._idle else None
            return old or self._new(), old is None
        except BaseException:
            self._give_up()
            raise

    def _give_up(self) -> None:
        self._mine.lent -= 1
        if not self._mine.lent:
            self._free.release()

    def _new(self) -> psycopg.Connection:
        """Connect. If the server is full, wait until there is room."""
        give_up, pause = time.monotonic() + _WAIT, 0.1
        while True:
            try:
                # Without prepared statements, which poolers may not support.
                return psycopg.connect(
                    **self._settings, autocommit=True, prepare_threshold=None
                )
            except psycopg.OperationalError as exc:
                if not _FULL.search(str(exc)) or time.monotonic() > give_up:
                    raise
            time.sleep(pause * random.uniform(0.5, 1.5))
            pause = min(2 * pause, 5)

    def take_back(self, connection: psycopg.Connection) -> None:
        """Keep a connection that is no longer in use, for a moment."""
        try:
            connection.rollback()       # if it is still in the middle of something
        except psycopg.Error:
            pass
        if connection.pgconn.transaction_status == TransactionStatus.IDLE:
            with self._lock:
                self._idle.append((time.monotonic(), connection))
                self._close_later()
        else:
            connection.close()
        self._give_up()

    def _close_later(self) -> None:
        if self._closing is None:
            self._closing = threading.Timer(_IDLE, self._close_idle)
            self._closing.daemon = True
            self._closing.start()

    def _close_idle(self) -> None:
        with self._lock:
            self._closing = None
            now = time.monotonic()
            old = [connection for since, connection in self._idle if now - since >= _IDLE]
            self._idle = [idle for idle in self._idle if now - idle[0] < _IDLE]
            if self._idle:
                self._close_later()
        for connection in old:
            connection.close()

    @classmethod
    def _close_all(cls) -> None:
        for (process, *_), connections in list(cls._all.items()):
            if process == os.getpid():
                for _, connection in connections._idle:
                    connection.close()


atexit.register(_Connections._close_all)


__all__ = ["DEFAULT_SCHEMA", "PostgresRepository"]
