"""JSONL-backed append-only transaction logs.

Each saved gateway mutation appends one JSON object to a ``.jsonl`` file.
Readers can tail the file, grep by operation name, or import it into
analytics tooling without parsing a monolithic JSON blob.

File format, one JSON object per line::

    {"transaction_id": "...", "operation": "register_hypothesis", "resource_type": "hypothesis",
     "identifier": "H-001", "timestamp": "2026-01-15T10:30:00+00:00", "payload_hash": "9f86d0...",
     "agent_id": "alice"}

``HashChainedTransactionLog`` adds ``prev_hash`` and ``entry_hash``, which
make later edits to the file detectable.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ._locking import exclusive_lock
from ..epistemic.codec import content_hash
from ..epistemic.ports import TransactionLog
from ..epistemic.types import Finding, Severity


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

        Returns:
            str: The transaction ID of this log entry.
        """
        entry = {
            "transaction_id": transaction_id or str(uuid.uuid4()),
            "operation": operation,
            "resource_type": resource_type,
            "identifier": identifier,
            "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
            "payload_hash": payload_hash,
            "agent_id": agent_id,
        }
        self._write(entry)
        return entry["transaction_id"]

    def _write(self, entry: dict[str, object]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")


class HashChainedTransactionLog(JsonlTransactionLog):
    """A transaction log in which past entries cannot be altered unnoticed.

    Every entry carries the hash of the one before it, so changing, removing,
    or reordering any entry breaks the chain from there on. ``verify`` finds
    the break.

    What this cannot detect on its own is entries cut off the end, or someone
    rewriting the whole file from the altered entry onwards. Keeping the
    latest ``head`` somewhere else, a commit for example, closes that gap.

    Entries written before chaining was in use are tolerated at the start of
    the file, and are covered by the chain from the first chained entry on.
    """

    @property
    def head(self) -> str:
        """Hash of the latest entry, or 64 zeros for an empty log."""
        return self._hash_of(self._last_line())

    def verify(self) -> list[Finding]:
        """Check the chain from start to end.

        Returns:
            list[Finding]: One CRITICAL finding per break. Empty means that
                no entry has been altered since it was written.
        """
        if not self._path.exists():
            return []
        findings: list[Finding] = []
        previous: str | None = None
        chained = False
        with self._path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh, start=1):
                source = f"{self._path.name}:{number}"
                try:
                    entry = json.loads(line)
                    recorded = entry.pop("entry_hash", None)
                except (ValueError, TypeError, AttributeError):
                    findings.append(Finding(Severity.CRITICAL, source, "Entry is not readable"))
                    previous = self._hash_of(line)
                    continue
                if recorded is None:
                    if chained:
                        findings.append(Finding(
                            Severity.CRITICAL, source, "Entry has been added outside the chain"
                        ))
                else:
                    chained = True
                    if recorded != content_hash(entry):
                        findings.append(Finding(
                            Severity.CRITICAL, source, "Entry has been altered since it was written"
                        ))
                    if entry.get("prev_hash") != (previous or _GENESIS):
                        findings.append(Finding(
                            Severity.CRITICAL, source,
                            "Entry does not follow on from the one before it: "
                            "something was altered, removed, or reordered",
                        ))
                previous = self._hash_of(line)
        return findings

    def _write(self, entry: dict[str, object]) -> None:
        with exclusive_lock(self._path):
            entry["prev_hash"] = self.head
            entry["entry_hash"] = content_hash(entry)
            super()._write(entry)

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

    @staticmethod
    def _hash_of(line: str) -> str:
        """Return a line's own hash, or a hash of its text if it has none."""
        line = line.strip()
        if not line:
            return _GENESIS
        try:
            return json.loads(line)["entry_hash"]
        except (ValueError, KeyError, TypeError):
            return content_hash(line)


class BufferedTransactionLog:
    """Holds log entries back until the changes they describe are saved.

    A session's changes exist only in memory until it saves. Logging them
    straight away would leave a record of changes that never happened if the
    session is abandoned.

    Args:
        log: The log that entries go to on ``flush``.
    """

    def __init__(self, log: TransactionLog) -> None:
        self._log = log
        self._pending: list[dict[str, object]] = []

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
    ) -> str:
        """Hold an entry back, returning the ID it will be logged under."""
        transaction_id = transaction_id or str(uuid.uuid4())
        self._pending.append({
            "operation": operation,
            "identifier": identifier,
            "resource_type": resource_type,
            "payload_hash": payload_hash,
            "agent_id": agent_id,
            "transaction_id": transaction_id,
            "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
        })
        return transaction_id

    def flush(self) -> None:
        """Write the held entries to the underlying log."""
        while self._pending:
            self._log.append(**self._pending[0])
            self._pending.pop(0)

    def discard(self) -> None:
        """Drop the held entries, because their changes were dropped."""
        self._pending.clear()


_GENESIS = "0" * 64

__all__ = ["BufferedTransactionLog", "HashChainedTransactionLog", "JsonlTransactionLog"]
