"""When evidence may be counted as separate."""
from __future__ import annotations

from datetime import date

import pytest

from episteme.epistemic.errors import BrokenReferenceError
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.invariants import validate_all
from episteme.epistemic.model import (
    Hypothesis,
    IndependenceGroup,
    Observation,
    PairwiseSeparation,
    Prediction,
)
from episteme.epistemic.types import PredictionStatus, Severity


def graph_with(*predictions, separation=False, groups=2):
    """Predictions as (hypotheses, group), or (hypotheses, group, status)."""
    graph = EpistemicGraph()
    for hid in ("H-1", "H-2"):
        graph = graph.register_hypothesis(Hypothesis(hid, "h"))
    for gid in [f"G-{number}" for number in range(1, groups + 1)]:
        graph = graph.register_independence_group(IndependenceGroup(gid, gid))
    if separation:
        graph = graph.add_pairwise_separation(PairwiseSeparation("S-1", "G-2", "G-1", "b"))
    for number, (hypotheses, group, *status) in enumerate(predictions, start=1):
        graph = graph.register_prediction(Prediction(
            f"P-{number}", "x", 1, hypothesis_ids=hypotheses, independence_group=group,
            status=status[0] if status else PredictionStatus.PENDING,
        ))
    return graph


def missing(graph):
    return [(f.source, f.severity) for f in validate_all(graph) if "pairwise_separation" in f.message]


def test_two_groups_about_the_same_hypothesis_need_a_reason():
    predictions = [({"H-1"}, "G-1"), ({"H-1", "H-2"}, "G-2")]
    assert missing(graph_with(*predictions)) == [("hypotheses/H-1", Severity.CRITICAL)]
    assert missing(graph_with(*predictions, separation=True)) == []


@pytest.mark.parametrize("predictions", [
    [({"H-1"}, "G-1"), ({"H-2"}, "G-2")],    # about different things
    [({"H-1"}, "G-1"), ({"H-1"}, None)],
    [({"H-1"}, "G-1"), ({"H-1"}, "G-1")],
    [(set(), "G-1"), (set(), "G-2")],
    [({"H-1"}, "G-1", PredictionStatus.SUPERSEDED), ({"H-1"}, "G-2")],
])
def test_nothing_is_asked_where_no_evidence_is_added_up(predictions):
    assert missing(graph_with(*predictions)) == []


def test_one_reason_can_hold_for_more_than_two_groups():
    graph = graph_with(({"H-1"}, "G-1"), ({"H-1"}, "G-2"), ({"H-1"}, "G-3"), groups=3)
    assert len(missing(graph)) == 3
    pair = graph.add_pairwise_separation(PairwiseSeparation("S-1", "G-1", "G-2", "b"))
    assert len(missing(pair)) == 2
    every = graph.add_pairwise_separation(
        PairwiseSeparation("S-1", "G-1", "G-2", "b", others={"G-3"})
    )
    assert missing(every) == []
    with pytest.raises(BrokenReferenceError, match="G-9 does not exist"):
        every.update_pairwise_separation(
            PairwiseSeparation("S-1", "G-1", "G-2", "b", others={"G-9"})
        )
    with pytest.raises(BrokenReferenceError, match="separations S-1"):
        every.remove_prediction("P-3").remove_independence_group("G-3")


def test_groups_that_rest_on_the_same_data_are_not_independent():
    graph = graph_with(({"H-1"}, "G-1"), ({"H-1"}, "G-2"), separation=True)
    alone = graph.register_observation(
        Observation("O-1", "d", 1, date(2026, 1, 1), predictions={"P-1"}))
    shared = alone.register_observation(
        Observation("O-2", "d", 1, date(2026, 1, 1), predictions={"P-1", "P-2"}))
    said = [
        [f for f in validate_all(g) if f.source == "pairwise_separations/S-1"]
        for g in (alone, shared)
    ]
    assert said[0] == []
    [finding] = said[1]
    assert finding.severity is Severity.WARNING and "but O-2 bears on" in finding.message
