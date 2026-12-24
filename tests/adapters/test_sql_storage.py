"""Keeping the record in a database: the same outcome as files, a few rows at a time."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import copy
import json
import random
import sqlite3
import sys

import pytest

import episteme as ep
from episteme.adapters.storage import open_storage
from episteme.client import SaveConflictError, Workspace
from episteme.epistemic.errors import TransactionConflictError
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.history import graph_state
from episteme.epistemic.model import Assumption, Hypothesis
from episteme.epistemic.overview import FINDINGS, LISTS, overview_of
from episteme.epistemic.types import AssumptionType

from storages import DATABASES, keep_in, setting


def state(graph):
    """Everything in a graph, with places in the order of registration by rank."""
    fields = graph_state(graph)
    places = sorted({f["sequence"] for f in fields.values() if f.get("sequence")})
    return {
        key: {**f, "sequence": places.index(f["sequence"])} if f.get("sequence") else f
        for key, f in fields.items()
    }


def noted(graph):
    """The findings, and what is waiting to be done."""
    overview = overview_of(graph)
    lists = {name: overview.first(name) for name in (FINDINGS, *LISTS)}
    assert all(overview.count(name) == len(notes) for name, notes in lists.items())
    return lists


def answers(client):
    """What there is to find by listing, searching, and in the history."""
    gateway, found = client.gateway, {}
    for resource, filters in [
        ("prediction", {}), ("prediction", {"status": "pending"}), ("prediction", {"hypothesis_ids": "H-3"}),
        ("prediction", {"hypothesis_ids": ["H-3", "H-4"], "status": "pending"}), ("prediction", {"predicted": 1}),
        ("prediction", {"observations": "O-3"}), ("assumption", {"used_in_hypotheses": "H-5"}),
        ("assumption", {"criticality": "load_bearing"}), ("hypothesis", {"notes": None}),
        ("hypothesis", {"status": "retracted"}), ("acceptance", {"reason": "r"}),
    ]:
        for limit, offset in [(None, 0), (3, 0), (3, 2), (500, 1)]:
            result = gateway.page(resource, filters, limit=limit, offset=offset)
            items = [{**item, "sequence": None} for item in result.data["items"]]
            found[resource, str(filters), limit, offset] = items, result.message
    for text in ("note", "NOTE 1", "h", "pred", "a-1", "status", "%", "_", "nothing like it"):
        for limit in (None, 2):
            result = gateway.search(text, limit=limit)
            found[text, limit] = result.data["items"], result.message
    for asked in ({}, {"identifier": "H-3"}, {"identifier": "P-7"}, {"agent_id": "ana"}, {"agent_id": "an%"},
                  {"resource": "assumption"}, {"identifier": "A-2", "agent_id": "ben"}, {"since": "2100-01-01"}):
        for limit in (None, 4):
            result = gateway.history(**asked, limit=limit)
            told = [(i["operation"], i["id"], i["who"], sorted(i["changes"])) for i in (result.data or {}).get("items", ())]
            found["history", str(asked), limit] = told, result.message
    return found


class Script:
    """Several sessions at once, making changes at random. The same for a seed."""

    def __init__(self, workspace, seed):
        self.workspace = workspace
        self.chance = random.Random(seed)
        with ep.connect(workspace=workspace) as client:
            for i in range(1, 25):
                client.register_assumption(f"A-{i}", "a", type="empirical")
                client.register_hypothesis(f"H-{i}", "h", assumptions=[f"A-{i}"])
                client.register_prediction(f"P-{i}", "o", 1, hypothesis_ids=[f"H-{i}"])
                client.register_observation(f"O-{i}", "d", 1, predictions=[f"P-{i}"], date="2026-01-01")
        self.sessions = [self.session(name) for name in ("ana", "ben", "cy")]
        self.outcomes = []
        self.made = 0

    def session(self, name):
        client = ep.connect(workspace=self.workspace, agent_id=name, raise_on_error=False)
        client.__enter__()      # so that nothing is saved before the script says so
        return client

    def pick(self, resource):
        """An ID that most likely exists."""
        return f"{resource}-{self.chance.randrange(1, 25)}"

    def new(self, resource):
        """An ID that may be new, or taken, or taken by another session meanwhile."""
        return f"{resource}-{self.chance.randrange(20, 90)}"

    def some(self, resource, most=2):
        return sorted({self.pick(resource) for _ in range(self.chance.randrange(0, most + 1))})

    def step(self):
        chance = self.chance
        number = chance.randrange(len(self.sessions))
        client = self.sessions[number]
        move = chance.random()
        if move < 0.35:
            return self.save(number)
        if move < 0.40:
            client.refresh()
            return "refresh"
        self.made += 1
        change = chance.choice([
            lambda: client.register_assumption(self.new("A"), "a", type="empirical", depends_on=self.some("A", 1)),
            lambda: client.register_hypothesis(self.new("H"), "h", assumptions=self.some("A"), depends_on=self.some("H", 1)),
            lambda: client.register_prediction(self.new("P"), "o", 1, hypothesis_ids=self.some("H"), tests_assumptions=self.some("A", 1)),
            lambda: client.register_prediction(self.new("P"), "o", 1, hypothesis_ids=self.some("H"), conditional_on=self.some("A", 1)),
            lambda: client.register_observation(self.new("O"), "d", 1, predictions=self.some("P"), date="2026-01-01"),
            lambda: client.register_observation(self.new("O"), "d", 2, predictions=self.some("P"), date="2026-01-01"),
            lambda: client.set("hypothesis", self.pick("H"), notes=f"note {self.made}"),
            lambda: client.set("assumption", self.pick("A"), criticality=chance.choice(["low", "load_bearing"])),
            lambda: client.set("observation", self.pick("O"), predictions=self.some("P")),
            lambda: client.set("prediction", self.pick("P"), hypothesis_ids=self.some("H")),
            lambda: client.transition("hypothesis", self.pick("H"), "retracted"),
            lambda: client.remove("observation", self.pick("O")),
            lambda: client.remove("prediction", self.pick("P")),
            lambda: client.remove("hypothesis", self.pick("H")),
            lambda: client.remove("assumption", self.pick("A")),
            lambda: client.register("acceptance", id=self.new("AC"), source=f"predictions/{self.pick('P')}", finding="f", reason="r"),
        ])
        result = change()
        return result.status, result.message, sorted(f.message for f in result.findings)

    def save(self, number):
        client = self.sessions[number]
        if not client.gateway.unsaved:
            return "nothing to save"
        try:
            client.save()
        except SaveConflictError as exc:
            # What is refused is dropped, as it is outside a block.
            client.refresh()
            return "conflict", exc.message
        return "saved", state(client.gateway.graph), noted(client.gateway.graph)

    def run(self, steps):
        for _ in range(steps):
            yield self.step()


@pytest.mark.parametrize("storage", DATABASES)
@pytest.mark.parametrize("seed", range(10))
def test_sessions_come_to_the_same_outcome_as_with_files(tmp_path, storage, seed, monkeypatch):
    # Small as it is, check only what a change reaches, as with a large record.
    monkeypatch.setattr("episteme.epistemic.invariants._WHOLE", 0)
    scripts = []
    for kind in ("files", storage):
        folder = tmp_path / kind
        folder.mkdir()
        keep_in(kind, folder)
        scripts.append(Script(folder, seed))
    monkeypatch.setattr("episteme.adapters._sql._PAGE", 3)      # so that there are several
    for ours, theirs in zip(*(script.run(150) for script in scripts), strict=True):
        assert ours == theirs
    files, database = (Workspace(script.workspace) for script in scripts)
    assert state(files.repo.load()) == state(database.repo.load())
    assert noted(files.repo.load()) == noted(database.repo.load())
    assert files.repo.check() == database.repo.check() == []
    ours, theirs = (answers(ep.connect(workspace=script.workspace)) for script in scripts)
    assert ours == theirs
    assert [e["operation"] for e in files.log.entries()] == [e["operation"] for e in database.log.entries()]


# ── What sessions can rely on ─────────────────────────────────────


@pytest.fixture(params=DATABASES)
def workspace(tmp_path, request, monkeypatch):
    monkeypatch.setattr("episteme.epistemic.invariants._WHOLE", 0)
    keep_in(request.param, tmp_path)
    with ep.connect(workspace=tmp_path) as client:
        for i in range(1, 6):
            client.register_assumption(f"A-{i}", "a", type="empirical")
            client.register_hypothesis(f"H-{i}", "h", assumptions=[f"A-{i}"])
            client.register_prediction(f"P-{i}", "o", 1, hypothesis_ids=[f"H-{i}"])
    return tmp_path


def test_a_session_goes_on_seeing_what_it_started_from(workspace):
    early = ep.connect(workspace=workspace)
    before = state(ep.connect(workspace=workspace).gateway.graph)
    with ep.connect(workspace=workspace) as other:
        other.set_hypothesis("H-1", notes="changed")
        other.remove("prediction", "P-2")
        other.register_hypothesis("H-9", "new", assumptions=["A-3"])
    assert state(early.gateway.graph) == before
    early.refresh()
    assert state(early.gateway.graph) == state(ep.connect(workspace=workspace).gateway.graph) != before


def count_replays(monkeypatch):
    """Count how often sessions had to start again."""
    from episteme.controlplane.gateway import Gateway
    replays, rebase = [], Gateway.rebase
    monkeypatch.setattr(
        Gateway, "rebase", lambda self, graph: replays.append(1) or rebase(self, graph)
    )
    return replays


def test_sessions_on_different_things_do_not_get_in_each_others_way(workspace, monkeypatch):
    replays = count_replays(monkeypatch)
    one, two = ep.connect(workspace=workspace), ep.connect(workspace=workspace)
    with one, two:
        one.register_prediction("P-10", "o", 1, hypothesis_ids=["H-1"])
        two.register_prediction("P-20", "o", 1, hypothesis_ids=["H-2"])
    assert not replays
    with one, two:
        one.set_hypothesis("H-1", notes="n")
        two.register_prediction("P-21", "o", 1, hypothesis_ids=["H-1"])
    assert replays
    assert ep.connect(workspace=workspace).validate() is not None
    assert Workspace(workspace).repo.check() == []


def test_a_prediction_held_back_does_not_pass_for_an_early_one(workspace):
    """What counts is when it is saved: until then nobody else can know of it."""
    late = ep.connect(workspace=workspace)
    with late:
        late.register_prediction("P-10", "o", 1, hypothesis_ids=["H-1"])
        with ep.connect(workspace=workspace) as other:
            other.register_observation("O-1", "d", 1, date="2026-01-01")
    for client in (late, ep.connect(workspace=workspace)):
        assert client.get_prediction("P-10").data.sequence > client.gateway.graph.last_sequence - 1
    stored = ep.connect(workspace=workspace)
    assert stored.get_observation("O-1").data.sequence < stored.get_prediction("P-10").data.sequence
    assert Workspace(workspace).repo.check() == []


def test_a_session_that_is_overtaken_again_and_again_gets_its_turn(workspace):
    repo = Workspace(workspace).repo
    mine = repo.load()
    assert "H-1" in mine.hypotheses
    overtaken = 0
    for number in range(10):
        with ep.connect(workspace=workspace) as other:
            other.set_hypothesis("H-1", notes=f"{number}")
        try:
            with repo.transaction(mine) as transaction:
                hypothesis = transaction.graph.hypotheses["H-1"]
                transaction.write(transaction.graph.update_hypothesis(hypothesis))
            break
        except TransactionConflictError:
            overtaken += 1
    assert overtaken == 3


def test_sessions_that_name_the_same_thing_at_once_do_not_mix_them_up(workspace):
    def work(number):
        given = []
        for _ in range(6):
            client = ep.connect(workspace=workspace, agent_id=f"w{number}")
            while True:
                try:
                    given.append(client.register_hypothesis(None, "Runoff matters").data.id)
                    break
                except ep.SaveConflictError as exc:
                    assert exc.name_taken
        return given

    with ThreadPoolExecutor(8) as pool:
        given = [each for ids in pool.map(work, range(8)) for each in ids]
    assert len(set(given)) == len(given) == 48 and "H-runoff-matters" in given
    assert len(ep.connect(workspace=workspace).gateway.graph.hypotheses) == 5 + 48


def test_a_dry_run_does_not_use_up_a_name(workspace):
    client = ep.connect(workspace=workspace)
    for dry_run in (True, True, False):
        named = client.register_hypothesis(None, "Runoff matters", dry_run=dry_run).data.id
        assert named == "H-runoff-matters"


def test_a_write_takes_few_trips_and_never_reads_a_whole_collection(workspace, monkeypatch):
    from episteme.adapters import _sql
    client = ep.connect(workspace=workspace)
    database = client._repo.database
    trips, read = [], type(database).read
    monkeypatch.setattr(
        type(database), "read", lambda self, *queries: trips.append(queries) or read(self, *queries)
    )
    monkeypatch.setattr(_sql._Snapshot, "all_ids", lambda self, resource: pytest.fail(resource))
    client.register_prediction("P-10", "o", 1, hypothesis_ids=["H-1"])
    client.set_hypothesis("H-2", notes="n")
    client.remove("prediction", "P-3")
    assert len(trips) <= 12


def test_a_new_entry_is_compared_with_the_latest_and_with_those_of_its_name(workspace, monkeypatch):
    from episteme.adapters import _sql
    from episteme.controlplane import similar as comparing
    statement = "Farm runoff lowers the oxygen in the lake"
    with ep.connect(workspace=workspace) as client:
        for name in ("H-runoff-early", "H-early"):
            client.register_hypothesis(name, statement)
    for i in range(6):
        ep.connect(workspace=workspace).register_hypothesis(f"H-{i}0", f"Something else, number {i}")
    with ep.connect(workspace=workspace) as client:
        client.register_hypothesis("H-late", statement + ", mostly")
        client.register_hypothesis("H-gone", statement)
        client.remove("hypothesis", "H-gone")

    def found(looked_at):
        monkeypatch.setattr(comparing, "_LOOKED_AT", looked_at)
        graph = ep.connect(workspace=workspace).gateway.graph
        return {each["id"] for each in comparing.similar(graph, "hypothesis", {"statement": statement}, most=9)}

    assert found(500) == {"H-early", "H-runoff-early", "H-late"}
    monkeypatch.setattr(_sql, "_LATELY", 3)
    monkeypatch.setattr(_sql._Snapshot, "all_ids", lambda self, resource: pytest.fail(resource))
    assert found(3) == {"H-runoff-early", "H-late"}


def test_notes_are_made_anew_when_the_checks_have_changed(workspace, monkeypatch):
    from episteme.adapters import _sql
    before = noted(Workspace(workspace).repo.load())
    monkeypatch.setattr(_sql, "CHECKS", _sql.CHECKS + 1)
    newer = ep.connect(workspace=workspace)
    assert newer.gateway.graph.overview is None and noted(newer.gateway.graph) == before
    newer.set_hypothesis("H-1", notes="n")
    assert newer.gateway.graph.overview is not None and noted(newer.gateway.graph) == before

    monkeypatch.undo()
    older = ep.connect(workspace=workspace)
    assert older.get_hypothesis("H-1").data.notes == "n"
    with pytest.raises(OSError, match="newer version"):
        older.set_hypothesis("H-1", notes="again")


def test_the_notes_on_a_graph_that_is_not_saved_yet_include_its_changes(workspace):
    client = ep.connect(workspace=workspace)
    with client:
        client.register_observation("O-1", "d", 1, predictions=["P-1"], date="2026-01-01")
        client.remove("prediction", "P-2")
        found = overview_of(client.gateway.graph)
        assert [note.about for note in found.first("awaiting_verdict")] == ["P-1"]
        assert [note.about for note in found.first("awaiting_evidence", 2)] == ["P-3", "P-4"]
        assert found.count("awaiting_evidence") == 3
        unsaved = noted(client.gateway.graph)
    assert noted(ep.connect(workspace=workspace).gateway.graph) == unsaved


def test_the_history_of_a_record_moves_with_it(workspace):
    client = ep.connect(workspace=workspace, agent_id="ana")
    client.set_hypothesis("H-1", notes="n")
    [latest, *_] = client.history("H-1").data
    assert (latest["who"], latest["changes"]["notes"]) == ("ana", [None, "n"])


def test_what_rests_on_one_assumption_is_not_read_for_each_change(workspace, monkeypatch):
    with ep.connect(workspace=workspace) as client:
        for i in range(10, 60):
            client.register_assumption(f"A-{i}", "a", type="empirical", depends_on=["A-1"])
            client.register_hypothesis(f"H-{i}", "h", assumptions=["A-1"])
            client.register_prediction(f"P-{i}", "o", 1, hypothesis_ids=[f"H-{i}"])
    client = ep.connect(workspace=workspace)
    snapshot = client.gateway.graph.hypotheses.base.snapshot
    trips, read = [], type(client._repo.database).read
    monkeypatch.setattr(
        type(client._repo.database), "read",
        lambda self, *queries: trips.append(queries) or read(self, *queries),
    )
    with client:
        client.register_prediction("P-9", "o", 1, hypothesis_ids=["H-10"])
        assert len(snapshot.nodes) < 15 and len(trips) < 10


def test_many_records_with_unusual_text_are_stored_as_they_are(workspace):
    texts = ["tab\there", "line\nbreak\r", "back\\slash \\N \\.", "\x00 \x1f", "50 % é 漢 🙂", "\ud800", "'\"{}?"]
    with ep.connect(workspace=workspace) as client:
        for i in range(600):
            client.register_observation(f"É-{i}", texts[i % len(texts)], 1, date="2026-01-01")
    graph = ep.connect(workspace=workspace).gateway.graph
    assert [o.description for o in graph.observations.values()] == [texts[i % len(texts)] for i in range(600)]
    assert list(graph.observations) == [f"É-{i}" for i in range(600)]
    assert Workspace(workspace).repo.check() == []


@pytest.mark.parametrize("text, found", [
    ("café", ["H-10", "H-11"]), ("CAFÉ", ["H-10", "H-11"]), ("caf", ["H-10", "H-11"]), ("漢字", ["H-12"]),
    ('"quoted"', ["H-13"]), ("back\\slash", ["H-13"]), ("100%", ["H-13"]), ("100_", []), ("é", ["H-10", "H-11"]),
    ("tag-b", ["H-12"]), ("tag-a,", []), ("statement", []), ("\ud800 100%", []), ("quoted " * 3_000, ["H-13"]),
    ("chaud LE", ["H-10"]), ("x" * 100_000, []),
])
def test_words_are_found_however_they_are_stored(workspace, text, found):
    with ep.connect(workspace=workspace) as client:
        client.register_hypothesis("H-10", "Le café est chaud")
        client.register_hypothesis("H-11", "LE CAFÉ")
        client.register_hypothesis("H-12", "漢字かな", tags=["tag-a", "tag-b"])
        client.register_hypothesis("H-13", 'a "quoted" back\\slash at 100%')
        unsaved = client.search(text).data
    assert [item["id"] for item in ep.connect(workspace=workspace).search(text).data] == found
    assert [item["id"] for item in unsaved] == found


@pytest.mark.parametrize("few", [3, 1_000])
def test_a_search_fetches_only_what_it_finds(workspace, monkeypatch, few):
    monkeypatch.setattr("episteme.adapters._sql._FEW", few)
    with ep.connect(workspace=workspace) as client:
        for i in range(10, 40):
            client.register_hypothesis(f"H-{i}", f"The yield is {'high' if i % 10 else 'low'}")
    for text, found in [("yield low", ["H-10", "H-20", "H-30"]), ("proposed", []), ("statement", []), ("A-1", [])]:
        client = ep.connect(workspace=workspace)
        assert [item["id"] for item in client.search(text, resource="hypothesis").data] == found
        fetched = client.gateway.graph.hypotheses.base.snapshot.nodes
        assert sorted(fetched) == [f"hypothesis/{identifier}" for identifier in found]


def test_a_large_graph_can_be_stored_over_another(workspace):
    """In bulk, what is replaced still ends before what replaces it begins."""
    repo = Workspace(workspace).repo
    graph = EpistemicGraph()
    for i in range(700):
        graph = graph.register_assumption(Assumption(f"A-{i}", "a", AssumptionType.EMPIRICAL))
        graph = graph.register_hypothesis(Hypothesis(f"H-{i}", "h", assumptions={f"A-{i}"}))
    for statement in ("first", "second"):
        for i in range(0, 700, 1 if statement == "second" else 7):
            changed = copy(graph.hypotheses[f"H-{i}"])
            changed.statement, changed.assumptions = statement, {f"A-{699 - i}"}
            graph = graph.update_hypothesis(changed)
        repo.save(graph)
        stored = Workspace(workspace).repo.load()
        assert noted(stored) == noted(graph)
        assert {k: {**f, "sequence": None} for k, f in graph_state(stored).items()} \
            == {k: {**f, "sequence": None} for k, f in graph_state(graph).items()}


def test_a_session_notices_that_the_database_was_set_back_to_a_backup(workspace):
    """What it has read is no longer there, although nothing newer has touched it."""
    def replace(repo, log):
        prefix, version = repo.database.prefix, repo.head().version - 1
        with repo.database.writing() as writer:
            writer.finish(
                (f"DELETE FROM {prefix}records WHERE added > ?", [(version,)]),
                (f"DELETE FROM {prefix}links WHERE added > ?", [(version,)]),
                (f"DELETE FROM {prefix}touched WHERE version > ?", [(version,)]),
                (f"DELETE FROM {prefix}log WHERE version > ?", [(version,)]),
                (f"UPDATE {prefix}records SET ended = ? WHERE ended > ?", [(2 ** 63 - 1, version)]),
                (f"UPDATE {prefix}links SET ended = ? WHERE ended > ?", [(2 ** 63 - 1, version)]),
                (f"UPDATE {prefix}head SET version = ?, logged = logged - 1, hash = ?, counts = ?",
                 [(version, log[-2]["entry_hash"], json.dumps(counts))]),
            )

    counts = dict(Workspace(workspace).repo.head().counts)
    with ep.connect(workspace=workspace) as other:
        other.register_hypothesis("H-6", "to be lost")
    repo = Workspace(workspace).repo
    session = ep.connect(workspace=workspace)
    assert session.get_hypothesis("H-6").data
    replace(repo, list(repo.log.entries()))
    assert repo.check() == []
    with ep.connect(workspace=workspace) as other:
        other.set_hypothesis("H-1", notes="another change under the same number")

    with pytest.raises(SaveConflictError, match="Non-existent"):
        session.register_prediction("P-9", "o", 1, hypothesis_ids=["H-6"])
    assert repo.check() == []


# ── SQLite files ──────────────────────────────────────────────────


@pytest.fixture
def folder(tmp_path):
    keep_in("sqlite", tmp_path)
    return tmp_path


def test_reading_creates_nothing(folder):
    client = ep.connect(workspace=folder)
    assert client.list_hypotheses().data == [] and client.validate() == []
    assert [path.name for path in folder.iterdir()] == ["episteme.toml"]


def test_the_file_can_be_kept_elsewhere(folder):
    (folder / "episteme.toml").write_text('[episteme]\nstorage = "sqlite:kept/here.db"\n')
    ep.connect(workspace=folder).register_hypothesis("H-1", "h")
    assert (folder / "kept" / "here.db").exists()


@pytest.mark.parametrize("prepare, message", [
    ("CREATE TABLE users (name)", "something else"),
    ("CREATE TABLE head (format); INSERT INTO head VALUES (99)", "newer version"),
])
def test_a_file_that_is_not_ours_to_write_to_is_refused(folder, prepare, message):
    path = folder / "project" / "data" / "episteme.db"
    path.parent.mkdir(parents=True)
    connection = sqlite3.connect(path)
    connection.executescript(prepare)
    connection.close()
    with pytest.raises(OSError, match=message):
        ep.connect(workspace=folder)


def test_a_change_made_past_episteme_is_reported(folder):
    ep.connect(workspace=folder).register_hypothesis("H-1", "as it was")
    connection = sqlite3.connect(folder / "project" / "data" / "episteme.db")
    connection.execute("UPDATE records SET body = replace(body, 'as it was', 'edited')")
    connection.commit()
    assert any("outside Episteme" in f.message for f in ep.connect(workspace=folder).validate(thorough=True))
    connection.execute("UPDATE log SET entry = replace(entry, 'as it was', 'edited')")
    connection.commit()
    connection.close()
    assert any("altered" in f.message for f in ep.connect(workspace=folder).validate(thorough=True))


# ── Moving, and putting things right ──────────────────────────────


@pytest.mark.parametrize("storage", DATABASES)
def test_a_record_can_be_moved_there_and_back(tmp_path, storage):
    data = tmp_path / "project" / "data"
    with ep.connect(workspace=tmp_path, agent_id="ana") as client:
        client.register_hypothesis("H-1", "h")
        client.register_prediction("P-1", "o", 1, hypothesis_ids=["H-1"])
        client.set_hypothesis("H-1", notes="n")
    before, graph = (data / "transactions.jsonl").read_text(), state(ep.connect(workspace=tmp_path).gateway.graph)

    Workspace(tmp_path).move_to(setting(storage, tmp_path))
    there = ep.connect(workspace=tmp_path)
    assert not Workspace(tmp_path).in_files
    assert state(there.gateway.graph) == graph and Workspace(tmp_path).check() == []
    there.set_hypothesis("H-1", notes="changed there")
    with pytest.raises(ValueError, match="already"):
        Workspace(tmp_path).move_to("files")

    for path in data.glob("*.json*"):
        path.unlink()
    Workspace(tmp_path).move_to("files")
    back = ep.connect(workspace=tmp_path)
    assert back.get_hypothesis("H-1").data.notes == "changed there"
    assert Workspace(tmp_path).check() == []
    assert (data / "transactions.jsonl").read_text().startswith(before)


def edit(folder):
    connection = sqlite3.connect(folder / "project" / "data" / "episteme.db")
    connection.execute("UPDATE records SET body = replace(body, 'as it was', 'edited')")
    connection.commit()
    connection.close()


@pytest.mark.parametrize("keep, statement", [("graph", "edited"), ("log", "as it was")])
def test_a_change_made_past_episteme_can_be_accepted_or_undone(folder, keep, statement):
    ep.connect(workspace=folder).register_hypothesis("H-1", "as it was")
    edit(folder)
    if keep == "graph":
        with pytest.raises(ValueError, match="why"):
            Workspace(folder).reconcile(keep)
    assert Workspace(folder).reconcile(keep, reason="a typo") == ["hypothesis/H-1"]
    assert ep.connect(workspace=folder).get_hypothesis("H-1").data.statement == statement
    assert Workspace(folder).check() == [] == Workspace(folder).reconcile(keep)


def test_there_is_nothing_to_merge_in_a_database(folder):
    with pytest.raises(ValueError, match="nothing to merge"):
        Workspace(folder).merge()


# ── PostgreSQL (the rest is in test_postgres.py) ──────────────────


def test_without_the_driver_it_says_what_to_install(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.delitem(sys.modules, "episteme.adapters.postgres", raising=False)
    with pytest.raises(ValueError, match=r"pip install 'episteme-research\[postgres\]'"):
        open_storage("postgresql://localhost/lab", tmp_path, tmp_path)
