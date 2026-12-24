"""JSONL-backed append-only transaction logs.

Each saved gateway mutation appends one JSON object to a ``.jsonl`` file.
Readers can tail the file, grep by operation name, or import it into
analytics tooling without parsing a monolithic JSON blob.

File format, one JSON object per line::

    {"transaction_id": "...", "operation": "register_hypothesis", "resource_type": "hypothesis",
     "identifier": "H-001", "timestamp": "2026-01-15T10:30:00+00:00", "payload_hash": "9f86d0...",
     "agent_id": "alice", "changes": {"hypothesis/H-001": [null, {"id": "H-001", "statement": "..."}]}}

``changes`` holds the old and new values of everything that changed (see
``epistemic/history.py``). Text that has been replaced or removed can therefore
still be read in the log. ``HashChainedTransactionLog`` adds ``prev_hash`` and ``entry_hash``, which
make later edits to the file detectable.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ._locking import exclusive_lock
from ..epistemic.codec import content_hash
from ..epistemic.history import GENESIS
from ..epistemic.ports import TransactionLog
from ..epistemic.types import Finding, Severity


CONFLICT_MARKER = re.compile(r"(<{7}|\|{7}|={7}|>{7})( |$)")
"""A line that git adds to a file it could not merge."""


def made_entry(
    operation: str,
    identifier: str,
    resource_type: str,
    *,
    payload_hash: str | None = None,
    agent_id: str | None = None,
    transaction_id: str | None = None,
    timestamp: str | None = None,
    changes: Mapping[str, object] | None = None,
    reason: str | None = None,
) -> dict[str, object]:
    """Put together a log entry from the arguments of ``TransactionLog.append``."""
    entry: dict[str, object] = {
        "transaction_id": transaction_id or str(uuid.uuid4()),
        "operation": operation,
        "resource_type": resource_type,
        "identifier": identifier,
        "timestamp": timestamp or _now(),
        "payload_hash": payload_hash,
        "agent_id": agent_id,
    }
    optional = {"changes": changes, "reason": reason}
    entry.update({name: value for name, value in optional.items() if value is not None})
    return entry


def chained(entry: dict[str, object], previous: str) -> dict[str, object]:
    """Give an entry its place in the chain, in place.

    Args:
        entry: The entry.
        previous: Hash of the entry it follows, unless it names one itself.
    """
    entry.setdefault("prev_hash", previous)
    entry["entry_hash"] = content_hash(entry)
    return entry


class JsonlTransactionLog:
    """``TransactionLog`` backed by a JSONL file.

    Entries are appended synchronously.  The file is opened in append
    mode for each write so the file descriptor is not held open between
    calls, which keeps the implementation simple and safe for concurrent
    readers.

    Args:
        path: Path to the ``.jsonl`` file.  The file and any parent
            directories are created on the first ``append`` call.
    """

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)

    # ── TransactionLog protocol ────────────────────────────────────

    def append(
        self,
        operation: str,
        identifier: str,
        resource_type: str,
        *,
        payload_hash: str | None = None,
        agent_id: str | None = None,
        transaction_id: str | None = None,
        timestamp: str | None = None,
        changes: Mapping[str, object] | None = None,
        reason: str | None = None,
    ) -> str:
        """Record a completed operation and return its transaction ID.

        Args:
            operation: Human-readable operation name,
                e.g. ``"register_hypothesis"``.
            identifier: The primary entity ID affected by this operation.
            resource_type: Canonical resource key (e.g. ``"hypothesis"``)
                for easy filtering without parsing the operation string.
            payload_hash: SHA-256 of the operation's payload.
            agent_id: Identity of the person or agent responsible.
            transaction_id: ID to use. Defaults to a new UUID4.
            timestamp: ISO 8601 time to use. Defaults to now, in UTC.
            changes: Everything the operation changed, with old and new values.
            reason: Why it was done.

        Returns:
            str: The transaction ID of this log entry.
        """
        entry = made_entry(
            operation, identifier, resource_type, payload_hash=payload_hash, agent_id=agent_id,
            transaction_id=transaction_id, timestamp=timestamp, changes=changes, reason=reason,
        )
        self._write(entry)
        return entry["transaction_id"]

    def entries(self) -> Iterator[dict[str, object]]:
        """Return the entries, oldest first, without lines that cannot be read."""
        for _, _, entry in self._lines():
            if entry is not None:
                yield entry

    def latest(
        self, identifier: str | None = None, agent_id: str | None = None
    ) -> Iterator[dict[str, object]]:
        """Return the entries, latest first. In a file, that is all of them."""
        return reversed(list(self.entries()))

    def lines(self) -> Iterator[str]:
        """Return the entries as they are written, one line of text each."""
        for _, line, _ in self._lines():
            yield line.rstrip("\n")

    def write_lines(self, lines: Iterable[str]) -> None:
        """Start the log with the lines of another, as they are."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.writelines(f"{line}\n" for line in lines)

    def last_entry(self) -> dict[str, object] | None:
        """Return the latest entry without reading the rest of the file."""
        return parsed(self._last_line())

    def _lines(self) -> Iterator[tuple[int, str, dict[str, object] | None]]:
        """Return each line's number and text, and its entry if it holds one."""
        if not self._path.exists():
            return
        with self._path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh, start=1):
                yield number, line, parsed(line)

    def _last_line(self) -> str:
        """Read the last line without reading the rest of the file."""
        if not self._path.exists():
            return ""
        with self._path.open("rb") as fh:
            position = fh.seek(0, os.SEEK_END)
            tail = b""
            while position > 0 and b"\n" not in tail.rstrip(b"\n"):
                step = min(4096, position)
                position -= step
                fh.seek(position)
                tail = fh.read(step) + tail
        lines = tail.rstrip(b"\n").splitlines()
        return lines[-1].decode("utf-8") if lines else ""

    def require_no_conflicts(self) -> None:
        """Refuse to go on if git has left a merge conflict in the file.

        Raises:
            ValueError: If it has. Entries added now would follow on from
                lines that are about to be deleted.
        """
        if CONFLICT_MARKER.match(self._last_line()):
            raise ValueError(f"{self._path} has conflicts from a git merge: run 'episteme merge'")

    @property
    def name(self) -> str:
        """The name of the file."""
        return self._path.name

    @contextmanager
    def all_or_nothing(self) -> Iterator[None]:
        """Take back the entries added in this context if an exception ends it.

        For someone who holds the lock, so that the entries are theirs.
        """
        size = self._path.stat().st_size if self._path.exists() else None
        try:
            yield
        except BaseException:
            if size is None:
                self._path.unlink(missing_ok=True)
            else:
                os.truncate(self._path, size)
            raise

    def _write(self, entry: dict[str, object]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a+b") as fh:
            if fh.tell():
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    fh.write(b"\n")    # an entry that a crash cut short
            fh.write(json.dumps(entry).encode("utf-8") + b"\n")


class HashChainedTransactionLog(JsonlTransactionLog):
    """A transaction log in which past entries cannot be altered unnoticed.

    Every entry carries the hash of the one before it, so changing, removing,
    or reordering any entry breaks the chain from there on. ``verify`` finds
    the break.

    When two copies of a log went separate ways, both continue from the same
    entry. ``join`` adds one that follows on from both.

    What this cannot detect on its own is entries cut off the end, or someone
    rewriting the whole file from the altered entry onwards. Entries cut off
    show when the log is compared with the graph. Keeping the latest ``head``
    somewhere else, a commit for example, closes the other gap.

    Entries written before chaining was in use are tolerated at the start of
    the file, and are covered by the chain from the first chained entry on.
    """

    @property
    def head(self) -> str:
        """Hash of the latest entry, or 64 zeros for an empty log."""
        line = self._last_line()
        return own_hash(line, parsed(line)) if line else GENESIS

    def entries(self) -> Iterator[dict[str, object]]:
        """Return the entries, oldest first, each with its place in the chain."""
        previous = GENESIS
        for _, line, entry in self._lines():
            own = own_hash(line, entry)
            if entry is not None:
                yield {"prev_hash": previous, **entry, "entry_hash": own}
            previous = own

    def join(
        self,
        main: str,
        merged: str,
        *,
        changes: Mapping[str, object],
        agent_id: str | None = None,
    ) -> str:
        """Add an entry that follows on from two others, ending their separation.

        Args:
            main: Hash of the last entry of one history.
            merged: Hash of the last entry of the other.
            changes: What turns the state after ``main`` into the joint one.
            agent_id: Identity of the person or agent responsible.

        Returns:
            str: Hash of the new entry.
        """
        entry = {
            "transaction_id": str(uuid.uuid4()),
            "operation": "merge",
            "resource_type": "graph",
            "identifier": "graph",
            "timestamp": _now(),
            "agent_id": agent_id,
            "changes": changes,
            "prev_hash": main,
            "merged_hash": merged,
        }
        self._write(entry)
        return entry["entry_hash"]

    def verify(self) -> list[Finding]:
        """Check the chain from start to end.

        Returns:
            list[Finding]: One CRITICAL finding per break, or one if separate
                histories were brought together without being joined. Empty
                means that no entry has been altered since it was written.
        """
        findings: list[Finding] = []

        def report(number: int, message: str) -> None:
            findings.append(Finding(Severity.CRITICAL, f"{self.name}:{number}", message))

        previous = GENESIS
        known, ends = {GENESIS}, {GENESIS}
        chained = False
        for number, line, entry in self._lines():
            own = own_hash(line, entry)
            follows = {previous}
            if CONFLICT_MARKER.match(line):
                report(number, "There is a conflict from a git merge: run 'episteme merge'")
            elif entry is None:
                report(number, "Entry is not readable")
            elif "entry_hash" not in entry:
                if chained:
                    report(number, "Entry has been added outside the chain")
            else:
                chained = True
                recorded = entry.pop("entry_hash")
                follows = {entry.get("prev_hash"), entry.get("merged_hash")} - {None}
                if recorded != content_hash(entry):
                    report(number, "Entry has been altered since it was written")
                if not follows or not follows <= known:
                    report(
                        number, "Entry does not follow on from the one before it: "
                        "something was altered, removed, or reordered",
                    )
            known.add(own)
            ends = ends - follows | {own}
            previous = own
        if len(ends) > 1 and not findings:
            findings.append(Finding(
                Severity.CRITICAL, self.name,
                f"{len(ends)} separate histories have been brought together, by a git merge "
                f"for example. Run 'episteme merge' to combine them",
            ))
        return findings

    def _write(self, entry: dict[str, object]) -> None:
        with exclusive_lock(self._path):
            super()._write(chained(entry, self.head))


class BufferedTransactionLog:
    """Holds log entries back until the changes they describe are saved.

    A session's changes exist only in memory until it saves. Logging them
    straight away would leave a record of changes that never happened if the
    session is abandoned. The repository logs them as part of the save.

    Args:
        log: The log that the entries are to go to.
    """

    def __init__(self, log: TransactionLog) -> None:
        self._log = log
        self._held: list[dict[str, object]] = []

    def append(
        self,
        operation: str,
        identifier: str,
        resource_type: str,
        *,
        payload_hash: str | None = None,
        agent_id: str | None = None,
        transaction_id: str | None = None,
        timestamp: str | None = None,
        changes: Mapping[str, object] | None = None,
        reason: str | None = None,
    ) -> str:
        """Hold an entry back, returning the ID it will be logged under."""
        transaction_id = transaction_id or str(uuid.uuid4())
        self._held.append({
            "operation": operation,
            "identifier": identifier,
            "resource_type": resource_type,
            "payload_hash": payload_hash,
            "agent_id": agent_id,
            "transaction_id": transaction_id,
            "timestamp": timestamp or _now(),
            "changes": changes,
            "reason": reason,
        })
        return transaction_id

    def entries(self) -> Iterator[Mapping[str, object]]:
        """Return the entries in the underlying log, then the held ones."""
        yield from self._log.entries()
        yield from self._held

    def latest(
        self, identifier: str | None = None, agent_id: str | None = None
    ) -> Iterator[Mapping[str, object]]:
        """Return the held entries, then those in the underlying log, latest first."""
        yield from reversed(self._held)
        yield from self._log.latest(identifier, agent_id)

    @property
    def held(self) -> list[dict[str, object]]:
        """The entries held back, as the arguments of ``append``."""
        return list(self._held)

    def amend(self, changes: Mapping[str, Mapping[str, object]]) -> None:
        """Replace what held entries say has changed.

        For when they turn out to apply to a newer graph than the one they
        were made on.

        Args:
            changes: The new ``changes`` by transaction ID.
        """
        for entry in self._held:
            entry["changes"] = changes.get(entry["transaction_id"], entry["changes"])

    def discard(self) -> None:
        """Let go of the held entries: they are logged, or their changes dropped."""
        self._held.clear()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parsed(line: str) -> dict[str, object] | None:
    """Return the entry a line holds, or ``None`` if it does not hold one."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def mentioned(entry: Mapping[str, object]) -> set[str]:
    """Return the IDs of the entities that an entry says something about."""
    changes = entry.get("changes")
    return {
        str(entry.get("identifier")),
        *(key.partition("/")[2] for key in (changes if isinstance(changes, dict) else ())),
    }


def own_hash(line: str, entry: dict[str, object] | None) -> str:
    """Return an entry's own hash, or a hash of its line if it has none."""
    return (entry or {}).get("entry_hash") or content_hash(line.strip())


__all__ = [
    "BufferedTransactionLog", "HashChainedTransactionLog", "JsonlTransactionLog", "chained",
    "made_entry", "mentioned", "own_hash", "parsed",
]
