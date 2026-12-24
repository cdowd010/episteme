"""Tests for the hash-chained and buffered transaction logs."""
from __future__ import annotations

import json

import pytest

from episteme.adapters import (
    BufferedTransactionLog,
    HashChainedTransactionLog,
    JsonlTransactionLog,
)


@pytest.fixture
def log(tmp_path):
    chained = HashChainedTransactionLog(tmp_path / "log.jsonl")
    for number in range(4):
        chained.append("register_hypothesis", f"H-{number}", "hypothesis", agent_id="a")
    return chained


def rewrite(log, change):
    lines = log._path.read_text().splitlines()
    log._path.write_text("\n".join(change(lines)) + "\n")


def test_untouched_log_verifies(log):
    assert log.verify() == []
    assert HashChainedTransactionLog(log._path.with_name("absent.jsonl")).verify() == []


def test_provenance_is_recorded(tmp_path):
    log = JsonlTransactionLog(tmp_path / "log.jsonl")
    log.append("op", "X", "r", payload_hash="ff", agent_id="alice", timestamp="2026-01-01T00:00:00+00:00")
    entry = json.loads((tmp_path / "log.jsonl").read_text())
    assert (entry["payload_hash"], entry["agent_id"], entry["timestamp"]) == (
        "ff", "alice", "2026-01-01T00:00:00+00:00")


@pytest.mark.parametrize("change, line, message", [
    (lambda ls: [ls[0], ls[1].replace("H-1", "H-9"), *ls[2:]], 2, "altered"),
    (lambda ls: [ls[0], *ls[2:]], 2, "does not follow on"),
    (lambda ls: [ls[0], ls[2], ls[1], ls[3]], 2, "does not follow on"),
    (lambda ls: [*ls[:2], '{"operation": "forged"}', *ls[2:]], 3, "outside the chain"),
    (lambda ls: [*ls[:2], "not json", *ls[2:]], 3, "not readable"),
    (lambda ls: [*ls[:2], "[1]", *ls[2:]], 3, "not readable"),
])
def test_tampering_is_found_and_located(log, change, line, message):
    rewrite(log, change)
    first = log.verify()[0]
    assert first.source == f"log.jsonl:{line}"
    assert message in first.message


def test_an_altered_entry_with_a_recomputed_hash_still_breaks_the_chain(log):
    from episteme.epistemic.codec import content_hash

    def forge(lines):
        entry = json.loads(lines[1])
        entry.pop("entry_hash")
        entry["identifier"] = "H-9"
        return [lines[0], json.dumps({**entry, "entry_hash": content_hash(entry)}), *lines[2:]]

    rewrite(log, forge)
    [finding] = log.verify()
    assert finding.source == "log.jsonl:3"


def test_head_exposes_truncation(log):
    head = log.head
    rewrite(log, lambda lines: lines[:-1])
    assert log.verify() == []
    assert log.head != head


def test_chain_continues_from_an_older_unchained_log(tmp_path):
    path = tmp_path / "log.jsonl"
    JsonlTransactionLog(path).append("op", "X", "r")
    chained = HashChainedTransactionLog(path)
    chained.append("op", "Y", "r")
    assert chained.verify() == []
    rewrite(chained, lambda lines: [lines[0].replace('"X"', '"Z"'), lines[1]])
    assert chained.verify() != []


def test_long_entries_are_chained_correctly(tmp_path):
    log = HashChainedTransactionLog(tmp_path / "log.jsonl")
    for size in (10_000, 1, 5_000, 4096):
        log.append("op", "x" * size, "r")
    assert log.verify() == []


def test_an_entry_cut_short_by_a_crash_does_not_spoil_the_next(log):
    log._path.write_text(log._path.read_text()[:-30])
    log.append("op", "X", "r")
    assert [f.message for f in log.verify()] == ["Entry is not readable"]
    assert log.last_entry()["identifier"] == "X"


def test_entries_are_held_back_under_the_promised_id(tmp_path):
    log = JsonlTransactionLog(tmp_path / "log.jsonl")
    log.append("op", "X", "r")
    buffered = BufferedTransactionLog(log)
    promised = buffered.append("op", "Y", "r", changes={"a": 1})
    assert [e["identifier"] for e in buffered.entries()] == ["X", "Y"]
    assert [e["identifier"] for e in log.entries()] == ["X"]
    buffered.amend({promised: {"a": 2}})
    [entry] = buffered.held
    assert (entry["transaction_id"], entry["changes"]) == (promised, {"a": 2})
    buffered.discard()
    assert buffered.held == []
