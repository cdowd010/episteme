"""Combining two versions of a graph."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.controlplane.check import check_refs
from episteme.controlplane.merge import merge_states
from episteme.epistemic.evidence import changed_terms, evidence_drift
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.history import build_graph, graph_state


def session(graph=None):
    return ep.connect(graph=graph or EpistemicGraph(), raise_on_error=True)


@pytest.fixture
def base():
    client = session()
    client.register_assumption("A-1", "a", type="empirical")
    client.register_hypothesis("H-1", "h", assumptions=["A-1"], tags=["x", "y"])
    client.register_prediction("P-1", "yield", 1, hypothesis_ids=["H-1"])
    client.register_observation("O-1", "d", 1, "2026-01-01", predictions=["P-1"])
    client.register_analysis("AN-1", path="fit.py")
    return client.gateway.graph


def merged(base, ours, theirs, **options):
    """Run both sides' work on the base, and merge the results."""
    states = []
    for work in (ours, theirs):
        client = session(base)
        work(client)
        states.append(graph_state(client.gateway.graph))
    outcome = merge_states(graph_state(base), *states, **options)
    graph = build_graph(outcome.state)
    assert check_refs(graph) == []
    return outcome, graph


def test_work_on_different_things_is_combined(base):
    outcome, graph = merged(
        base,
        lambda c: (c.register_hypothesis("H-2", "2", assumptions=["A-1"], depends_on=["H-1"]),
                   c.set_hypothesis("H-1", notes="n")),
        lambda c: (c.register_hypothesis("H-3", "3", assumptions=["A-1"]),
                   c.set_hypothesis("H-1", statement="H"),
                   c.transition_prediction("P-1", "not_yet_testable")),
    )
    assert not (outcome.conflicts or outcome.renamed or outcome.kept)
    assert set(graph.hypotheses) == {"H-1", "H-2", "H-3"}
    assert (graph.hypotheses["H-1"].notes, graph.hypotheses["H-1"].statement) == ("n", "H")
    assert graph.assumptions["A-1"].used_in_hypotheses == {"H-1", "H-2", "H-3"}
    assert graph.predictions["P-1"].status.value == "not_yet_testable"


def test_lists_take_what_both_sides_did(base):
    outcome, graph = merged(
        base,
        lambda c: c.set_hypothesis("H-1", tags=["x", "ours"]),
        lambda c: c.set_hypothesis("H-1", tags=["x", "y", "theirs"]),
    )
    assert graph.hypotheses["H-1"].tags == {"x", "ours", "theirs"}
    assert not outcome.conflicts


@pytest.mark.parametrize("prefer, statement", [(None, "ours"), ("ours", "ours"), ("theirs", "theirs")])
def test_a_field_both_changed_needs_a_decision(base, prefer, statement):
    outcome, graph = merged(
        base,
        lambda c: c.set_hypothesis("H-1", statement="ours", notes="same"),
        lambda c: c.set_hypothesis("H-1", statement="theirs", notes="same"),
        prefer=prefer,
    )
    [conflict] = outcome.conflicts
    assert (conflict.entity, conflict.field) == ("hypothesis/H-1", "statement")
    assert (conflict.ours, conflict.theirs) == ("ours", "theirs")
    assert graph.hypotheses["H-1"].statement == statement


@pytest.mark.parametrize("swap", [False, True])
def test_a_claim_changed_on_one_side_after_the_other_had_evidence_is_noticed(base, swap):
    client = session(base)
    client.register_prediction("P-2", "yield", 1)

    def change_first(client):
        client.set_prediction("P-2", predicted=2)
        client.register_observation("O-2", "d", 2, "2026-01-01", predictions=["P-2"])

    def observe(client):
        client.register_observation("O-3", "d", 1, "2026-01-01", predictions=["P-2"])

    sides = (observe, change_first) if swap else (change_first, observe)
    outcome, graph = merged(client.gateway.graph, *sides)
    assert not outcome.conflicts
    assert changed_terms(graph.predictions["P-2"]) == {"predicted": (1, 2)}


def test_the_same_id_used_twice_keeps_both(base):
    def theirs(client):
        client.register_hypothesis("H-2", "theirs")
        client.register_prediction("P-2", "y", 1, hypothesis_ids=["H-2", "H-1"])
        client.register_observation("O-2", "d", 5, "2026-01-01", predictions=["P-2"])
        client.set_prediction("P-2", status="refuted", observed=5, adjudication_rationale={
            "text": "t", "evidence_refs": ["O-2", "O-1", "doi:x"]})

    def ours(client):
        client.register_hypothesis("H-2", "ours")
        client.register_observation("O-2", "other", 7, "2026-01-01", predictions=["P-1"])

    outcome, graph = merged(base, ours, theirs)
    assert outcome.renamed == {"hypothesis/H-2": "H-2-2", "observation/O-2": "O-2-2"}
    assert graph.hypotheses["H-2"].statement == "ours"
    assert graph.hypotheses["H-2-2"].statement == "theirs"
    prediction = graph.predictions["P-2"]
    assert prediction.hypothesis_ids == {"H-1", "H-2-2"}
    assert prediction.terms_at_evidence["hypothesis_ids"] == ["H-1", "H-2-2"]
    assert prediction.observations == {"O-2-2"}
    refs = [ref.partition("@")[0] for ref in prediction.adjudication_rationale.evidence_refs]
    assert refs == ["O-2-2", "O-1", "doi:x"]
    assert evidence_drift(graph, prediction.adjudication_rationale) == []


def test_what_was_tested_is_renamed_along(base):
    def theirs(client):
        client.register_assumption("A-2", "theirs", type="empirical")
        client.register_hypothesis("H-2", "theirs", assumptions=["A-2"])
        client.register_prediction("P-2", "y", 1, hypothesis_ids=["H-2"], observed=5, status="refuted",
                                   adjudication_rationale="t")

    def ours(client):
        client.register_hypothesis("H-2", "ours")
        client.register_assumption("A-2", "ours", type="empirical")

    _, graph = merged(base, ours, theirs)
    assert graph.predictions["P-2"].grounds == {
        "H-2-2": {"statement": "theirs", "refutation_criteria": None, "assumptions": ["A-2-2"]}}


def test_reviews_from_both_sides_are_kept(base):
    client = session(base)
    client.set_prediction("P-1", status="confirmed", observed=1, adjudication_rationale={
        "text": "t", "evidence_refs": ["O-1"], "authored_by": "ana"})

    def reviewed(name):
        def work(client):
            by = ep.connect(graph=client.gateway.graph, agent_id=name)
            by.review("P-1", agree=True)
            client.gateway.adopt(by.gateway.graph)
        return work

    outcome, graph = merged(client.gateway.graph, reviewed("ben"), reviewed("cy"))
    assert not outcome.conflicts
    assert {r.id: (r.by, r.prediction) for r in graph.reviews.values()} == {
        "R-P-1": ("ben", "P-1"), "R-P-1-2": ("cy", "P-1")}


def test_renaming_does_not_hide_that_evidence_was_edited(base):
    def theirs(client):
        client.register_observation("O-2", "d", 5, "2026-01-01", predictions=["P-1"])
        client.set_prediction("P-1", status="refuted", observed=5, adjudication_rationale={
            "text": "t", "evidence_refs": ["O-2"]})
        client.set_observation("O-2", value=6)

    _, graph = merged(
        base, lambda c: c.register_observation("O-2", "mine", 1, "2026-01-01"), theirs)
    assert evidence_drift(graph, graph.predictions["P-1"].adjudication_rationale) == [
        "O-2-2 has changed since it was cited"]


def test_the_same_entity_on_both_sides_is_one(base):
    outcome, graph = merged(
        base,
        lambda c: c.register_hypothesis("H-2", "same"),
        lambda c: (c.register_hypothesis("H-2", "same"),
                   c.register_prediction("P-2", "y", 1, hypothesis_ids=["H-2"])),
    )
    assert not outcome.renamed and set(graph.hypotheses) == {"H-1", "H-2"}


def test_a_removal_stands_if_nothing_speaks_against_it(base):
    outcome, graph = merged(
        base, lambda c: c.remove("analysis", "AN-1"), lambda c: c.set_hypothesis("H-1", notes="n"))
    assert not graph.analyses and not outcome.kept


@pytest.mark.parametrize("swap", [False, True])
def test_a_removed_entity_is_kept_if_the_other_side_needs_it(base, swap):
    works = [lambda c: c.remove("analysis", "AN-1"),
             lambda c: c.register_hypothesis("H-2", "2", analyses=["AN-1"])]
    outcome, graph = merged(base, *(reversed(works) if swap else works))
    assert outcome.kept == ["analysis/AN-1"]
    assert graph.analyses["AN-1"].hypotheses_covered == {"H-2"}

    works[1] = lambda c: c.set("analysis", "AN-1", path="other.py")
    outcome, graph = merged(base, *(reversed(works) if swap else works))
    assert outcome.kept == ["analysis/AN-1"] and graph.analyses["AN-1"].path == "other.py"


def test_an_observation_taken_away_on_one_side_stays_noted(base):
    _, graph = merged(
        base, lambda c: c.remove("observation", "O-1"),
        lambda c: c.register_observation("O-2", "d", 1, "2026-01-01", predictions=["P-1"]))
    assert graph.predictions["P-1"].observations == {"O-2"}
    assert graph.predictions["P-1"].withdrawn_observations == {"O-1"}


def test_an_observation_that_is_kept_is_not_noted_as_taken_away(base):
    _, graph = merged(
        base, lambda c: c.remove("observation", "O-1"),
        lambda c: c.set_observation("O-1", notes="important"))
    assert graph.predictions["P-1"].observations == {"O-1"}
    assert graph.predictions["P-1"].withdrawn_observations == set()


def test_two_halves_of_a_circle_are_reported(base):
    client = session(base)
    client.register_hypothesis("H-2", "2")
    client.register_hypothesis("H-9", "rests on the circle, is not in it", depends_on=["H-2"])
    base = client.gateway.graph
    one, other = session(base), session(base)
    one.set_hypothesis("H-1", depends_on=["H-2"])
    other.set_hypothesis("H-2", depends_on=["H-1"])
    outcome = merge_states(*(graph_state(g) for g in (
        base, one.gateway.graph, other.gateway.graph)))
    found = check_refs(build_graph(outcome.state))
    assert [f.source for f in found if "circular" in f.message] == [
        "hypotheses/H-1", "hypotheses/H-2"]
