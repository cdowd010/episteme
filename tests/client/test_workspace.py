"""The stored graph and its log: in step, out of step, and brought back."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading

import pytest

import episteme as ep
from episteme.adapters import HashChainedTransactionLog, JsonlTransactionLog, JsonRepository
from episteme.client import HistoryError, Workspace
from episteme.epistemic.history import graph_state


def work(folder, who="ada"):
    return ep.connect(workspace=folder, agent_id=who, raise_on_error=True)


def held(folder, who="ada"):
    """A session whose changes wait for save(), as they do in a with block."""
    client = work(folder, who)
    client.__enter__()
    return client


@pytest.fixture
def folder(tmp_path):
    with work(tmp_path) as client:
        client.register_assumption("A-1", "a", type="empirical")
        client.register_hypothesis("H-1", "first wording", assumptions=["A-1"])
    return tmp_path


def data(folder, name):
    return folder / "project" / "data" / name


def edit(folder, old, new):
    path = data(folder, "graph.json")
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def problems(folder):
    return [f for f in ep.connect(workspace=folder).validate() if ".json" in f.source]


def test_a_project_and_its_log_are_in_step(folder):
    with work(folder) as client:
        client.set_hypothesis("H-1", statement="second wording")
        client.save_snapshot("s")
        client.transition_hypothesis("H-1", "deferred")
        client.load_snapshot("s")
    assert problems(folder) == []


# ── A setting that leads elsewhere ────────────────────────────────


def set_storage(folder, value):
    (folder / "episteme.toml").write_text(f'[episteme]\nstorage = "{value}"\n')


def test_a_record_is_not_taken_for_empty_when_the_setting_was_changed_by_hand(folder):
    before = data(folder, "graph.json").read_bytes()
    set_storage(folder, "sqlite")
    with pytest.raises(ValueError, match="set it back to 'files', and use 'episteme move'"):
        ep.connect(workspace=folder)
    with pytest.raises(ValueError, match="There is a record in"):
        Workspace(folder).move_to("sqlite")
    assert data(folder, "graph.json").read_bytes() == before

    set_storage(folder, "files")
    Workspace(folder).move_to("sqlite")
    assert work(folder).get_hypothesis("H-1").data.statement == "first wording"


def test_the_same_goes_for_a_database_that_the_setting_no_longer_names(tmp_path):
    set_storage(tmp_path, "sqlite")
    with work(tmp_path) as client:
        client.register_hypothesis("H-1", "kept in the database from the start")
    set_storage(tmp_path, "files")
    with pytest.raises(ValueError, match="set it back to 'sqlite'"):
        ep.connect(workspace=tmp_path)


def test_an_empty_project_can_be_set_to_a_database_by_hand(tmp_path):
    Workspace(tmp_path).create()
    set_storage(tmp_path, "sqlite")
    with work(tmp_path) as client:
        client.register_hypothesis("H-1", "h")
    assert not data(tmp_path, "graph.json").exists()
    assert work(tmp_path).get_hypothesis("H-1").data.statement == "h"


# ── History ───────────────────────────────────────────────────────


def test_history_tells_what_was_there_before_and_who_changed_it(folder):
    with work(folder, "bob") as client:
        client.set_hypothesis("H-1", statement="second wording")
    client = work(folder)
    client.set_assumption("A-1", notes="n")    # not saved yet
    latest, *_ = client.history("H-1").data
    assert latest["changes"] == {"statement": ["first wording", "second wording"]}
    assert (latest["who"], latest["operation"], latest["id"]) == ("bob", "update_hypothesis", "H-1")

    everything = client.history().data
    assert [item["id"] for item in everything] == ["A-1", "H-1", "H-1", "A-1"]
    assert client.history(limit=1).data == everything[:1]
    assert [i["who"] for i in client.history(agent_id="bob").data] == ["bob"]
    assert client.history(resource="assumption").data == [everything[0], everything[3]]
    assert client.history(since="2999-01-01").data == []
    assert len(client.history(since="2000-01-01").data) == 4


def test_history_includes_what_a_change_elsewhere_did_to_an_entity(folder):
    client = work(folder)
    client.register_prediction("P-1", "y", 1)
    client.register_prediction("P-2", "y", 2, supersedes="P-1")
    latest = client.history("P-1").data[0]
    assert (latest["operation"], latest["id"]) == ("register_prediction", "P-2")
    assert latest["changes"] == {"status": ["pending", "superseded"]}
    # Links kept up by the graph are not news.
    assert [i["id"] for i in client.history("A-1").data] == ["A-1"]


def test_history_of_something_unknown_and_without_a_workspace(folder):
    client = ep.connect(workspace=folder, raise_on_error=False)
    assert client.history("H-404").status == "error"
    assert client.history(resource="nope").status == "error"
    without = ep.connect(repo=JsonRepository(folder / "x.json"), raise_on_error=False)
    assert without.history().status == "error"


def test_removed_text_can_still_be_read(folder):
    with work(folder) as client:
        client.remove("hypothesis", "H-1")
    assert work(folder).history("H-1").data[0]["changes"]["statement"] == ["first wording", None]


# ── Starting late ─────────────────────────────────────────────────


@pytest.mark.parametrize("before", ["no log", "a log without values"])
def test_history_that_starts_late_begins_with_the_whole_graph(folder, before):
    log = data(folder, "transactions.jsonl")
    log.unlink()
    if before != "no log":
        JsonlTransactionLog(log).append("register_hypothesis", "H-1", "hypothesis")
        assert problems(folder) == []
    else:
        [finding] = problems(folder)
        assert finding.severity.name == "WARNING" and "no log" in finding.message
    with work(folder) as client:
        client.set_hypothesis("H-1", statement="second wording")
    operations = [json.loads(line)["operation"] for line in log.read_text().splitlines()]
    assert operations[-2:] == ["baseline", "update_hypothesis"]
    assert problems(folder) == []
    assert work(folder).history("H-1").data[0]["changes"]["statement"][0] == "first wording"
    with work(folder) as client:
        client.set_hypothesis("H-1", statement="third")
    assert log.read_text().count('"baseline"') == 1
    edit(folder, "third", "doctored")
    assert any("doctored" in f.message for f in problems(folder))


# ── Changed outside Episteme ──────────────────────────────────────


@pytest.mark.parametrize("old, new, said", [
    ("first wording", "doctored", "hypothesis H-1: statement is 'doctored', but 'first wording'"),
    ('"id": "H-1"', '"id": "H-2"', "hypothesis H-2 is not in the log"),
    ('"id": "H-1"', '"id": "H-2"', "hypothesis H-1 is in the log, but not in the graph"),
])
def test_an_edited_graph_is_noticed_and_stays_noticed(folder, old, new, said):
    edit(folder, old, new)
    assert any(said in f.message and f.severity.name == "CRITICAL" for f in problems(folder))
    with work(folder) as client:
        client.set_assumption("A-1", notes="n")
    assert any(said in f.message for f in problems(folder))


def test_a_missing_graph_is_noticed_and_brought_back(folder):
    before = graph_state(ep.connect(workspace=folder).gateway.graph)
    data(folder, "graph.json").unlink()
    [finding] = problems(folder)
    assert "missing" in finding.message and "2 entities" in finding.message
    assert Workspace(folder).reconcile("log")
    assert graph_state(ep.connect(workspace=folder).gateway.graph) == before
    assert problems(folder) == []


def test_entries_cut_off_the_log_are_noticed(folder):
    log = data(folder, "transactions.jsonl")
    log.write_text("".join(log.read_text().splitlines(True)[:-1]))
    assert any("H-1 is not in the log" in f.message for f in problems(folder))


def test_many_differences_are_summed_up(tmp_path):
    with work(tmp_path) as client:
        for number in range(30):
            client.register_hypothesis(f"H-{number}", "wording")
    edit(tmp_path, "wording", "doctored")
    found = problems(tmp_path)
    assert len(found) == 21 and "10 more entities" in found[-1].message


def test_changes_from_outside_can_be_accepted(folder):
    edit(folder, "first wording", "corrected")
    stored = Workspace(folder)
    with pytest.raises(HistoryError, match="Say why"):
        stored.reconcile("graph")
    assert stored.reconcile("graph", reason="typo", agent_id="ada") == ["hypothesis/H-1"]
    assert problems(folder) == []
    latest = work(folder).history("H-1").data[0]
    assert latest["reason"] == "typo" and latest["who"] == "ada"
    assert latest["changes"] == {"statement": ["first wording", "corrected"]}
    assert stored.reconcile("graph", reason="again") == []


def test_changes_from_outside_can_be_undone(folder):
    edit(folder, "first wording", "doctored")
    other = work(folder)
    assert Workspace(folder).reconcile("log") == ["hypothesis/H-1"]
    client = work(folder)
    assert client.get_hypothesis("H-1").data.statement == "first wording"
    [backup] = client.list_snapshots()
    client.load_snapshot(backup)
    assert work(folder).get_hypothesis("H-1").data.statement == "doctored"
    other.set_assumption("A-1", notes="n")    # notices that the file has been replaced since
    assert problems(folder) == []
    stored = work(folder)
    assert stored.get_hypothesis("H-1").data.statement == "doctored"
    assert stored.get_assumption("A-1").data.notes == "n"


def test_an_unreadable_graph_can_be_rebuilt(folder):
    data(folder, "graph.json").write_text("{")
    with pytest.raises(ValueError, match="not valid JSON"):
        Workspace(folder).reconcile("graph", reason="r")
    Workspace(folder).reconcile("log")
    assert problems(folder) == []
    assert len(list(data(folder, ".").glob("graph-unreadable-*.json"))) == 1


def test_a_log_that_was_altered_is_not_relied_on(folder):
    log = data(folder, "transactions.jsonl")
    log.write_text(log.read_text().replace("first wording", "doctored"))
    assert any("altered" in f.message for f in problems(folder))
    for attempt in (lambda w: w.reconcile("log"), lambda w: w.merge()):
        with pytest.raises(HistoryError, match="altered"):
            attempt(Workspace(folder))


def test_a_folder_that_cannot_be_written_to_can_be_checked(folder):
    data(folder, ".lock").unlink()
    data(folder, ".").chmod(0o555)
    try:
        assert problems(folder) == []
    finally:
        data(folder, ".").chmod(0o755)


# ── Two sessions ──────────────────────────────────────────────────


def test_no_session_comes_between_saving_the_graph_and_the_log(folder, monkeypatch):
    mine, theirs = held(folder), held(folder, "bob")
    mine.register_hypothesis("H-2", "mine")
    theirs.register_hypothesis("H-3", "theirs")
    append, other = HashChainedTransactionLog.append, []

    def interrupted(*args, **entry):
        logged = append(*args, **entry)
        if not other:
            other.append(threading.Thread(target=theirs.save))
            other[0].start()
            other[0].join(0.3)
        return logged

    monkeypatch.setattr(HashChainedTransactionLog, "append", interrupted)
    mine.save()
    other[0].join()
    assert [e["identifier"] for e in Workspace(folder).log.entries()][-2:] == ["H-2", "H-3"]


def test_the_log_stays_in_step_when_changes_are_combined(folder):
    mine, theirs = work(folder), work(folder, "bob")
    mine.register_hypothesis("H-2", "mine", assumptions=["A-1"])
    theirs.register_hypothesis("H-3", "theirs", assumptions=["A-1"])
    theirs.save()
    mine.save()
    assert problems(folder) == []


def test_a_result_is_not_credited_to_a_later_parameter_value(folder):
    with work(folder) as client:
        client.register_parameter("PAR-1", "n", 1)
        client.register_analysis("AN-1", path="fit.py", uses_parameters=["PAR-1"])
    mine = work(folder)
    mine.record_analysis_result("AN-1", 0.5)    # computed with n = 1
    with work(folder, "bob") as theirs:
        theirs.set_parameter("PAR-1", value=2)
    mine.save()
    client = work(folder)
    assert client.get_analysis("AN-1").data.last_result_parameters["PAR-1"]["value"] == 1
    assert any("stale" in f.message for f in client.validate())


@pytest.mark.parametrize("rationale", [
    {"text": "t", "evidence_refs": ["O-1"]},
    {"text": "t", "evidence_refs": ["O-1"], "authored_by": "carol"},
])
def test_a_decision_is_not_credited_to_evidence_edited_later(folder, rationale):
    with work(folder) as client:
        client.register_prediction("P-1", "y", 1)
        client.register_observation("O-1", "d", 1, "2026-01-01", predictions=["P-1"])
    mine = work(folder)
    mine.set_prediction("P-1", status="confirmed", observed=1, adjudication_rationale=rationale)
    with work(folder, "bob") as theirs:
        theirs.set_observation("O-1", value=9)
    mine.save()
    client = work(folder)
    assert any("O-1 has changed since it was cited" in f.message for f in client.validate())
    assert client.get_prediction("P-1").data.adjudication_rationale.authored_by == (
        rationale.get("authored_by", "ada"))


# ── After a git merge ─────────────────────────────────────────────


@pytest.fixture
def git(folder, monkeypatch):
    """The project in a git repository, with a second branch checked out."""
    if shutil.which("git") is None:
        pytest.skip("needs git")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")

    def run(*args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=folder, capture_output=True, text=True,
        )

    def commit():
        run("add", "-A")
        assert run("commit", "-qm", "x").returncode == 0

    (folder / ".gitignore").write_text(".lock\n")
    run("init", "-q", "-b", "main")
    commit()

    def diverge(ours, theirs, attributes=""):
        """Work on two branches, and merge the second into the first."""
        (folder / ".gitattributes").write_text(attributes)
        commit()
        run("switch", "-qc", "other")
        for who, change in (("bob", theirs), ("ada", ours)):
            with work(folder, who) as client:
                change(client)
            commit()
            run("switch", "-q", "main")
        return run("merge", "other")
    return diverge


def test_a_git_merge_is_completed(folder, git):
    assert git(
        lambda c: c.register_hypothesis("H-2", "ours", assumptions=["A-1"]),
        lambda c: (c.register_hypothesis("H-2", "theirs", assumptions=["A-1"]),
                   c.set_hypothesis("H-1", notes="n")),
    ).returncode != 0
    with pytest.raises(ValueError, match="episteme merge"):
        ep.connect(workspace=folder)
    report = Workspace(folder).merge(agent_id="ada")
    assert report.merged and report.renamed == {"hypothesis/H-2": "H-2-2"}
    assert problems(folder) == []
    client = work(folder)
    assert client.get_hypothesis("H-1").data.notes == "n"
    assert client.get_hypothesis("H-2-2").data.statement == "theirs"
    assert client.history().data[0]["operation"] == "merge"
    with pytest.raises(HistoryError, match="only one history"):
        Workspace(folder).merge()


def test_nothing_is_saved_while_the_log_has_a_conflict(folder, git):
    """Git may merge the graph file by itself, and not the log."""
    open_session = work(folder, "carol")
    git(lambda c: c.register_hypothesis("H-2", "ours"),
        lambda c: c.register_hypothesis("H-3", "theirs"), attributes="graph.json merge=union\n")
    assert "<<<<<<<" in data(folder, "transactions.jsonl").read_text()
    stored = data(folder, "graph.json").read_bytes()
    with pytest.raises(ValueError, match="episteme merge"):
        open_session.register_hypothesis("H-9", "h")
    assert data(folder, "graph.json").read_bytes() == stored
    Workspace(folder).merge()
    open_session.save()
    assert problems(folder) == []
    assert len(work(folder).list_hypotheses().data) == 4


def test_a_merge_with_a_conflict_changes_nothing_until_it_is_decided(folder, git):
    git(lambda c: c.set_hypothesis("H-1", statement="ours"),
        lambda c: c.set_hypothesis("H-1", statement="theirs"))
    before = data(folder, "graph.json").read_text()
    report = Workspace(folder).merge()
    assert not report.merged and report.conflicts[0].field == "statement"
    assert data(folder, "graph.json").read_text() == before
    assert Workspace(folder).merge(prefer="theirs").merged
    assert work(folder).get_hypothesis("H-1").data.statement == "theirs"
    assert problems(folder) == []


def test_a_merge_that_git_completed_by_itself_is_noticed(folder, git):
    """The lines of both logs are kept, without a conflict to look at."""
    git(lambda c: c.register_hypothesis("H-2", "ours"),
        lambda c: c.register_hypothesis("H-3", "theirs"),
        attributes="*.jsonl merge=union\ngraph.json -merge\n")
    assert any("episteme merge" in f.message for f in problems(folder))
    with work(folder) as client:    # work goes on regardless
        client.register_hypothesis("H-4", "later")
    assert any("episteme merge" in f.message for f in problems(folder))
    assert Workspace(folder).merge().merged
    assert problems(folder) == []
    assert {h.id for h in work(folder).list_hypotheses().data} == {"H-1", "H-2", "H-3", "H-4"}


def test_a_new_project_is_ready_for_git(folder, git):
    Workspace(folder).create()
    kept_out = ("project/.cache/x", "project/data/.lock", "project/data/graph.json.1.tmp")
    git(lambda c: c.register_hypothesis("H-2", "ours"),
        lambda c: c.register_hypothesis("H-3", "theirs"))
    (folder / ".gitignore").unlink()    # what the other tests here rely on
    ignored = subprocess.run(["git", "check-ignore", *kept_out, "project/data/graph.json"],
                             cwd=folder, capture_output=True, text=True).stdout.split()
    assert tuple(ignored) == kept_out
    for name in ("transactions.jsonl", "graph.json"):
        assert "<<<<<<<" not in data(folder, name).read_text()
    assert Workspace(folder).merge().merged and problems(folder) == []
    assert {h.id for h in work(folder).list_hypotheses().data} == {"H-1", "H-2", "H-3"}


def test_an_entry_on_both_sides_of_a_conflict_counts_once(folder):
    """As git writes it with merge.conflictStyle=diff3, after a cherry-pick."""
    log = data(folder, "transactions.jsonl")
    with work(folder) as client:
        client.register_hypothesis("H-2", "picked")
    common, stored, sides = log.read_text(), data(folder, "graph.json").read_text(), []
    for number in (3, 4):
        log.write_text(common)
        data(folder, "graph.json").write_text(stored)
        with work(folder) as client:
            client.register_hypothesis(f"H-{number}", "h")
        sides.append("".join(log.read_text().splitlines(True)[-2:]))
    start = "".join(common.splitlines(True)[:-1])
    log.write_text(
        f"{start}<<<<<<< HEAD\n{sides[0]}||||||| base\n=======\n{sides[1]}>>>>>>> other\n"
    )
    assert Workspace(folder).merge().merged
    assert problems(folder) == []
    assert log.read_text().count("picked") == 1


def test_three_histories(folder, tmp_path):
    """Two branches merged at once, or one after the other without combining them."""
    log = data(folder, "transactions.jsonl")
    common, sides = log.read_text(), []
    stored = data(folder, "graph.json").read_text()
    for number in (2, 3, 4):
        log.write_text(common)
        data(folder, "graph.json").write_text(stored)
        with work(folder) as client:
            client.register_hypothesis(f"H-{number}", "h", assumptions=["A-1"])
        sides.append(log.read_text().removeprefix(common))
    log.write_text(common + "".join(sides))
    assert "3 separate histories" in problems(folder)[0].message
    assert Workspace(folder).merge().merged
    assert problems(folder) == []
    assert len(work(folder).list_hypotheses().data) == 4


def test_histories_without_values_cannot_be_combined(folder):
    log = data(folder, "transactions.jsonl")
    log.unlink()
    JsonlTransactionLog(log).append("register_hypothesis", "H-1", "hypothesis")
    common, stored = log.read_text(), data(folder, "graph.json").read_text()
    sides = []
    for number in (2, 3):
        log.write_text(common)
        data(folder, "graph.json").write_text(stored)
        with work(folder) as client:
            client.register_hypothesis(f"H-{number}", "h")
        sides.append(log.read_text().removeprefix(common))
    log.write_text(common + "".join(sides))
    with pytest.raises(HistoryError, match="when the two sides parted"):
        Workspace(folder).merge()
