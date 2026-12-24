"""Keeps a graph and its log in a SQLite file.

SQLite comes with Python, so this needs nothing else. Any number of processes
on one computer can use the file at the same time. They read without waiting
for each other, and save one after the other. For sessions on several
computers, use a database server: SQLite files do not work over a network.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import weakref

from ._sql import FORMAT, SCHEMA, Query, SqlRepository

_WAIT = 60
"""How many seconds to wait for others to finish saving."""


class SqliteRepository(SqlRepository):
    """A ``GraphRepository`` in a SQLite file.

    Args:
        path: The file. It is created, with its folder, by the first save.

    Raises:
        OSError: If it cannot be opened, or is something else.
    """

    def __init__(self, path: Path | str) -> None:
        super().__init__(_SqliteDatabase(Path(path)))


class _SqliteDatabase:
    prefix = ""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.name = path.name
        self._idle: list[sqlite3.Connection] = []
        weakref.finalize(self, _close, self._idle)

    def read(self, *queries: Query) -> list[list[tuple]]:
        with self._connection(reading=True) as connection:
            return _SqliteWriter(connection).read(*queries)

    @contextmanager
    def writing(self) -> Iterator[_SqliteWriter]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield _SqliteWriter(connection)
            finally:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")

    def change(self, query: Query) -> list[tuple]:
        with self.writing() as writer:
            [rows] = writer.read(query)
            writer.finish()
        return rows

    def among(self, column: str) -> str:
        return f"{column} IN (SELECT value FROM json_each(?))"

    def several(self, values: Iterable[str]) -> str:
        return json.dumps(list(values))

    @contextmanager
    def _connection(self, *, reading: bool = False) -> Iterator[sqlite3.Connection]:
        """Lend a connection to one thread at a time."""
        try:
            if reading and not self._idle and not self._path.exists():
                with closing(sqlite3.connect(":memory:", isolation_level=None)) as nothing_yet:
                    _create_tables(nothing_yet)
                    yield nothing_yet
                return
            connection = self._idle.pop() if self._idle else self._open()
            try:
                yield connection
            finally:
                self._idle.append(connection)
        except sqlite3.Error as exc:
            raise OSError(f"{self._path}: {exc}") from exc

    def _open(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            self._path, timeout=_WAIT, isolation_level=None, check_same_thread=False
        )
        try:
            connection.execute("PRAGMA synchronous = FULL")
            self._check_tables(connection)
        except BaseException:
            connection.close()
            raise
        return connection

    def _check_tables(self, connection: sqlite3.Connection) -> None:
        """Make sure that the file is a record, creating the tables if it is new."""
        listing = "SELECT name FROM sqlite_master"
        if not connection.execute(listing).fetchall():
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute(listing).fetchall():    # nobody else was first
                _create_tables(connection)
            connection.execute("COMMIT")
        if ("head",) not in connection.execute(listing).fetchall():
            raise OSError(f"{self._path} is a database of something else")
        [stored] = connection.execute("SELECT format FROM head").fetchone()
        if stored > FORMAT:
            raise OSError(f"{self._path} is from a newer version of Episteme: update it")


def _create_tables(connection: sqlite3.Connection) -> None:
    for statement in SCHEMA:
        connection.execute(statement.format(s="", t="TEXT", hot="", keyed=" WITHOUT ROWID"))


class _SqliteWriter:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def read(self, *queries: Query) -> list[list[tuple]]:
        return [self._connection.execute(*query).fetchall() for query in queries]

    def finish(self, *statements: tuple[str, Sequence[Sequence[object]]]) -> None:
        for sql, rows in statements:
            self._connection.executemany(sql, rows)
        self._connection.execute("COMMIT")


def _close(connections: list[sqlite3.Connection]) -> None:
    while connections:
        connections.pop().close()


__all__ = ["SqliteRepository"]
