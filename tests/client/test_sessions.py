"""Saving, sharing a workspace between sessions, and recovering from trouble."""
from __future__ import annotations

import json
from multiprocessing import get_context

import pytest

import episteme as ep
from episteme.adapters import HashChainedTransactionLog


def log_of(workspace):
    return HashChainedTransactionLog(workspace / "project" / "data" / "transactions.jsonl")


def log_entries(workspace):
    path = workspace / "project" / "data" / "transactions.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def workspace(tmp_path):
    with ep.connect(workspace=tmp_path, raise_on_error=True) as client:
        client.register_hypothesis("H-1", "first")
        client.register_prediction("P-1", "yield", 1, hypothesis_ids=["H-1"])
    return tmp_path


# ── Saving ────────────────────────────────────────────────────────


def test_version_advances_once_per_save(workspace):
    assert ep.connect(workspace=workspace).gateway.graph.version == 1
    with ep.connect(workspace=workspace) as client:
        client.set_hypothesis("H-1", notes="a")
        client.set_hypothesis("H-1", notes="b")
        client.save()
        client.set_hypothesis("H-1", notes="c")
    assert ep.connect(workspace=workspace).gateway.graph.version == 3


def test_reading_writes_nothing(tmp_path):
    with ep.connect(workspace=tmp_path) as client:
        client.list_hypotheses()
        client.validate()
    assert list(tmp_path.iterdir()) == []


def test_failed_block_is_not_saved_and_not_logged(workspace):
    logged = len(log_entries(workspace))
    with pytest.raises(RuntimeError):
        with ep.connect(workspace=workspace) as client:
            client.set_hypothesis("H-1", notes="half done")
            raise RuntimeError("script crashed")
    assert ep.connect(workspace=workspace).get_hypothesis("H-1").data.notes is None
    assert len(log_entries(workspace)) == logged


def test_log_records_who_and_what(workspace):
    with ep.connect(workspace=workspace, agent_id="alice") as client:
        result = client.set_hypothesis("H-1", notes="a")
    entry = log_entries(workspace)[-1]
    assert entry["transaction_id"] == result.transaction_id
    assert (entry["agent_id"], entry["operation"]) == ("alice", "update_hypothesis")
    assert len(entry["payload_hash"]) == 64
    assert log_of(workspace).verify() == []


def test_a_block_with_a_failure_saves_nothing(workspace):
    with pytest.raises(ep.EpistemeClientError, match="already exists"):
        with ep.connect(workspace=workspace) as client:
            client.set_hypothesis("H-1", notes="lost")
            client.register_hypothesis("H-1", "duplicate")
    assert ep.connect(workspace=workspace).get_hypothesis("H-1").data.notes is None


# ── Two sessions at once ──────────────────────────────────────────


def test_changes_to_different_things_combine(workspace):
    one, two = ep.connect(workspace=workspace), ep.connect(workspace=workspace)
    one.register_hypothesis("H-2", "from one")
    one.set_hypothesis("H-1", notes="from one")
    two.register_hypothesis("H-3", "from two")
    two.set_hypothesis("H-1", source="from two")
    two.transition_prediction("P-1", "not_yet_testable")
    one.save()
    two.save()

    final = ep.connect(workspace=workspace)
    assert {h.id for h in final.list_hypotheses().data} == {"H-1", "H-2", "H-3"}
    hypothesis = final.get_hypothesis("H-1").data
    assert (hypothesis.notes, hypothesis.source) == ("from one", "from two")
    assert len(log_entries(workspace)) == 2 + 5
    assert log_of(workspace).verify() == []


@pytest.mark.parametrize("theirs, ours, reason", [
    (lambda c: c.set_hypothesis("H-1", notes="x"), lambda c: c.set_hypothesis("H-1", notes="y"), "changed notes"),
    (lambda c: c.register_hypothesis("H-2", "x"), lambda c: c.register_hypothesis("H-2", "y"), "already exists"),
    (lambda c: c.remove_prediction("P-1"), lambda c: c.set_prediction("P-1", notes="y"), "not found"),
    (lambda c: c.set_prediction("P-1", notes="x"), lambda c: c.remove_prediction("P-1"), "changed notes"),
    (lambda c: c.transition_prediction("P-1", "not_yet_testable"), lambda c: c.set_prediction("P-1", observed=1, status="confirmed"), "."),
    (lambda c: c.transition_hypothesis("H-1", "retracted"),
     lambda c: c.register_prediction("P-2", "y", 1, hypothesis_ids=["H-1"]), "blocked.*retracted"),
])
def test_incompatible_changes_are_refused_and_nothing_is_lost(workspace, theirs, ours, reason):
    one, two = ep.connect(workspace=workspace), ep.connect(workspace=workspace)
    assert theirs(one).status == ours(two).status == "ok"
    one.save()
    held = two.gateway.graph
    with pytest.raises(ep.SaveConflictError, match=f"(?s){reason}"):
        two.save()
    assert ep.connect(workspace=workspace).gateway.graph == one.gateway.graph
    assert two.gateway.graph is held          # still there to look at

    two.refresh()
    assert two.gateway.graph == one.gateway.graph
    two.save()                                # nothing left over to save or log
    assert len(log_entries(workspace)) == 3


def test_own_successive_edits_are_not_a_conflict(workspace):
    one, two = ep.connect(workspace=workspace), ep.connect(workspace=workspace)
    two.set_hypothesis("H-1", notes="draft")
    two.set_hypothesis("H-1", notes="final")
    one.register_hypothesis("H-2", "x")
    one.save()
    two.save()
    assert ep.connect(workspace=workspace).get_hypothesis("H-1").data.notes == "final"


def _register_many(workspace, worker, count):
    for number in range(count):
        with ep.connect(workspace=workspace, agent_id=f"w{worker}", raise_on_error=True) as client:
            client.register_observation(
                f"OBS-{worker}-{number}", "d", number, "2026-05-01", predictions=["P-1"]
            )


def test_competing_processes_lose_nothing(workspace):
    """Every process links to the same prediction, so every save contends."""
    context = get_context("spawn")
    workers = [context.Process(target=_register_many, args=(workspace, w, 8)) for w in range(6)]
    for process in workers:
        process.start()
    for process in workers:
        process.join(60)
        assert process.exitcode == 0

    client = ep.connect(workspace=workspace)
    assert len(client.list_observations().data) == 48
    assert len(client.get_prediction("P-1").data.observations) == 48
    assert client.gateway.graph.version == 1 + 48
    assert len(log_entries(workspace)) == 2 + 48
    assert log_of(workspace).verify() == []
    assert not [f for f in client.validate() if f.severity.name == "CRITICAL"]


# ── Snapshots ─────────────────────────────────────────────────────


def test_loading_a_snapshot_can_be_undone(workspace):
    with ep.connect(workspace=workspace) as client:
        client.save_snapshot("phase-1")
        client.register_hypothesis("H-2", "phase two")
    with ep.connect(workspace=workspace) as client:
        backup = client.load_snapshot("phase-1")
    client = ep.connect(workspace=workspace)
    assert [h.id for h in client.list_hypotheses().data] == ["H-1"]
    assert client.gateway.graph.version == 3    # moves on, never back
    assert client.list_snapshots() == ["phase-1", backup]
    assert log_entries(workspace)[-1]["operation"] == "restore_snapshot"

    with client:
        client.load_snapshot(backup)
    assert len(ep.connect(workspace=workspace).list_hypotheses().data) == 2


def test_loading_a_snapshot_never_discards_someone_elses_save(workspace):
    one, two = ep.connect(workspace=workspace), ep.connect(workspace=workspace)
    two.save_snapshot("start")
    one.register_hypothesis("H-2", "x")
    one.save()
    two.load_snapshot("start")
    with pytest.raises(ep.SaveConflictError, match="discard newer changes"):
        two.save()


def test_snapshots_need_a_workspace():
    with pytest.raises(ValueError, match="workspace"):
        ep.connect(graph=ep.connect(workspace=".").gateway.graph).save_snapshot("x")


def test_validate_reports_a_log_that_was_tampered_with(workspace):
    assert not [f for f in ep.connect(workspace=workspace).validate() if "jsonl" in f.source]
    path = workspace / "project" / "data" / "transactions.jsonl"
    path.write_text(path.read_text().replace("H-1", "H-7", 1))
    assert [f.source for f in ep.connect(workspace=workspace).validate()
            if "jsonl" in f.source] == ["transactions.jsonl:1"]
