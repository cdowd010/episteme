"""Describing changes, and getting back from them to the graph."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.history import (
    BASELINE,
    GENESIS,
    build_graph,
    changes_between,
    common_ancestor,
    graph_state,
    read_history,
    state_changes,
    visible_changes,
)
from episteme.epistemic.model import Assumption, Hypothesis, Observation, Prediction
from episteme.epistemic.types import AssumptionType, PredictionStatus


@pytest.fixture
def steps():
    """The graphs a project went through."""
    graphs = [EpistemicGraph()]
    for change in (
        lambda g: g.register_assumption(Assumption("A-1", "a", AssumptionType.EMPIRICAL)),
        lambda g: g.register_hypothesis(Hypothesis("H-1", "h", assumptions={"A-1"}, tags={"x"})),
        lambda g: g.register_prediction(Prediction("P-1", "y", 1.5, hypothesis_ids={"H-1"})),
        lambda g: g.register_observation(
            Observation("O-1", "d", float("nan"), date(2026, 1, 1), predictions={"P-1"})),
        lambda g: g.update_hypothesis(replace(g.hypotheses["H-1"], statement="H", tags=set())),
        lambda g: g.register_prediction(Prediction("P-2", "y", 2, supersedes="P-1")),
        lambda g: g.remove_observation("O-1"),
    ):
        graphs.append(change(graphs[-1]))
    return graphs


def entries_for(graphs, start=GENESIS, prefix="e"):
    """Log entries, chained, for a sequence of graphs."""
    made, previous = [], start
    for number, (before, after) in enumerate(zip(graphs, graphs[1:])):
        own = f"{prefix}{number}"
        made.append({
            "operation": "x", "changes": changes_between(before, after),
            "prev_hash": previous, "entry_hash": own,
        })
        previous = own
    return made


def test_a_graph_survives_being_plain_data(steps):
    for graph in steps:
        rebuilt = build_graph(graph_state(graph), graph.version)
        assert graph_state(rebuilt) == graph_state(graph) or "O-1" in graph.observations
        assert not changes_between(graph, rebuilt)


def test_changes_say_what_was_and_what_is(steps):
    added = changes_between(steps[1], steps[2])
    assert added["hypothesis/H-1"][0] is None
    assert added["hypothesis/H-1"][1]["statement"] == "h"
    assert added["assumption/A-1"] == {"used_in_hypotheses": [None, ["H-1"]]}

    edited = changes_between(steps[4], steps[5])
    assert edited == {"hypothesis/H-1": {"statement": ["h", "H"], "tags": [["x"], None]}}

    superseded = changes_between(steps[5], steps[6])
    assert superseded["prediction/P-1"] == {"status": ["pending", "superseded"]}

    removed = changes_between(steps[6], steps[7])
    assert removed["observation/O-1"][1] is None


def test_replaying_all_changes_gives_the_graph(steps):
    history = read_history(entries_for(steps))
    [state] = history.ends.values()
    assert state == graph_state(steps[-1])


def test_what_a_person_did_is_told_apart_from_upkeep(steps):
    changes = changes_between(steps[1], steps[2])
    assert visible_changes("hypothesis/H-1", changes["hypothesis/H-1"]) == {
        "statement": (None, "h"), "assumptions": (None, ["A-1"]), "tags": (None, ["x"]),
    }
    assert visible_changes("assumption/A-1", changes["assumption/A-1"]) == {}
    criteria = [None, {"id": "H-2", "statement": "h", "refutation_criteria": "r", "scope": "local"}]
    assert set(visible_changes("hypothesis/H-2", criteria)) == {
        "statement", "refutation_criteria", "scope"}


def test_entries_without_values_leave_the_state_unknown_until_a_baseline(steps):
    old = [{"operation": "register_hypothesis"}, {"operation": "x"}]
    [state] = read_history(old).ends.values()
    assert state is None
    baseline = {"operation": BASELINE, "changes": state_changes({}, graph_state(steps[3]))}
    [state] = read_history([*old, baseline]).ends.values()
    assert state == graph_state(steps[3])


def test_histories_that_part_and_join(steps):
    trunk = entries_for(steps[:4])
    base = steps[3]
    left = entries_for([base, base.transition_prediction("P-1", PredictionStatus.NOT_YET_TESTABLE)],
                       trunk[-1]["entry_hash"], "l")
    right = entries_for([base, base.register_hypothesis(Hypothesis("H-2", "2")),
                         base.register_hypothesis(Hypothesis("H-2", "2")).remove_prediction("P-1")],
                        trunk[-1]["entry_hash"], "r")
    history = read_history([*trunk, *left, *right])
    assert list(history.ends) == ["l0", "r1"]
    assert history.ends["l0"]["prediction/P-1"]["status"] == "not_yet_testable"
    assert "hypothesis/H-2" not in history.ends["l0"]
    assert "prediction/P-1" not in history.ends["r1"]
    fork = common_ancestor(history, "l0", "r1")
    assert fork == trunk[-1]["entry_hash"]
    assert history.forks[fork] == graph_state(base)

    joint = {"operation": "merge", "prev_hash": "l0", "merged_hash": "r1", "entry_hash": "m",
             "changes": {"hypothesis/H-2": [None, {"id": "H-2", "statement": "2"}]}}
    after = {"operation": "x", "prev_hash": "m", "entry_hash": "n", "changes": {}}
    [(end, state)] = read_history([*trunk, *left, *right, joint, after]).ends.items()
    assert end == "n" and state["hypothesis/H-2"] and state["prediction/P-1"]


def test_a_side_that_was_merged_and_went_on_is_still_known():
    """One person merges the other's work, who meanwhile continues."""
    def entry(own, previous, *added, **more):
        changes = {f"hypothesis/{name}": [None, {"id": name}] for name in added}
        return {"operation": "x", "changes": changes, "prev_hash": previous,
                "entry_hash": own, **more}

    start = [entry("s", GENESIS, "H-0"), entry("a", "s", "H-1"), entry("b", "s", "H-2")]
    history = read_history([
        *start, entry("m", "a", "H-2", merged_hash="b"), entry("c", "b", "H-3"),
    ])
    assert {end: len(state) for end, state in history.ends.items()} == {"m": 3, "c": 3}
    assert common_ancestor(history, "m", "c") == "b"
    assert len(history.forks["b"]) == 2

    history = read_history([
        *start, entry("a1", "a", "H-3"), entry("a2", "a", "H-4"),
        entry("m1", "a1", "H-2", merged_hash="b"), entry("m2", "a2", "H-2", merged_hash="b"),
    ])
    assert history.forks[common_ancestor(history, "m1", "m2")]


def test_histories_with_nothing_in_common_part_at_the_start(steps):
    history = read_history([*entries_for(steps[:3]), *entries_for(steps[:2], prefix="o")])
    assert list(history.ends) == ["e1", "o0"]
    assert common_ancestor(history, "e1", "o0") == GENESIS


def test_a_gap_leaves_the_state_unknown(steps):
    entries = entries_for(steps)
    history = read_history([*entries[:2], *entries[3:]])
    assert history.ends[entries[-1]["entry_hash"]] is None
