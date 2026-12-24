"""Which entries are shown to whoever registers one that says much the same."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.controlplane.similar import similar
from episteme.epistemic.graph import EpistemicGraph

OXYGEN = "Farm runoff lowers the oxygen in the lake"


@pytest.fixture
def graph():
    client = ep.connect(graph=EpistemicGraph())
    client.register_hypothesis("H-1", OXYGEN)
    client.register_hypothesis("H-2", "Warm water keeps the trout from breeding")
    client.register_hypothesis("H-3", "The lake gets less light in winter")
    client.register_hypothesis("H-4", "h")
    client.register_prediction("P-1", "oxygen at the inflow in July, in mg/L", "< 5")
    client.register_prediction("P-2", "oxygen at the inflow in July, in mg/L", "< 6", supersedes="P-1")
    client.register_analysis("AN-1", path="oxygen.py")
    return client.gateway.graph


def found(graph, resource, **fields):
    return [each["id"] for each in similar(graph, resource, fields)]


@pytest.mark.parametrize("statement, expected", [
    ("Runoff from farms is lowering oxygen in this lake", ["H-1"]),
    ("Trout stop breeding when the water is warm", ["H-2"]),
    ("Trout eat fewer flies in winter", []),
    ("Fish", []),
    ("h", []),
    ("", []),
])
def test_what_says_the_same_in_other_words_is_found(graph, statement, expected):
    assert found(graph, "hypothesis", statement=statement) == expected


def test_the_closest_comes_first_and_no_more_than_asked_for(graph):
    client = ep.connect(graph=graph)
    client.register_hypothesis("H-5", OXYGEN + " in July")
    client.register_hypothesis("H-6", OXYGEN + " and the pond nearby, as people say")
    assert found(client.gateway.graph, "hypothesis", statement=OXYGEN) == ["H-1", "H-5"]


def test_what_was_superseded_or_is_named_by_the_entry_is_left_out(graph):
    observable = "oxygen at the inflow in July, in mg/L"
    assert found(graph, "prediction", observable=observable) == ["P-2"]
    assert found(graph, "prediction", observable=observable, supersedes="P-2") == []
    assert found(graph, "hypothesis", statement=OXYGEN, id="H-1") == []


def test_some_things_are_not_compared(graph):
    assert found(graph, "analysis", path="oxygen.py") == []
