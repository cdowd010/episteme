"""Collections that keep their changes apart, and finding who links where."""
from __future__ import annotations

from datetime import date
import random

import pytest

from episteme.epistemic import _layers
from episteme.epistemic._layers import Layer, may_differ
from episteme.epistemic.codec import COLLECTIONS
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.links import outgoing, reverse, parse
from episteme.epistemic.model import Assumption, Hypothesis, Observation, Prediction
from episteme.epistemic.types import AssumptionType


@pytest.mark.parametrize("seed", range(40))
def test_a_layer_behaves_as_a_dict_does(seed):
    chance = random.Random(seed)
    base = {f"K-{i}": i for i in range(chance.randrange(0, 60))}
    layer, mirror = Layer("hypothesis", dict(base)), dict(base)
    kept = []
    for _ in range(300):
        key = f"K-{chance.randrange(0, 80)}"
        move = chance.random()
        if move < 0.45:
            layer[key] = mirror[key] = chance.random()
        elif move < 0.75 and key in mirror:
            del layer[key], mirror[key]
        elif move < 0.85:
            kept.append((layer, dict(mirror)))
            layer = layer.copy()
        assert list(layer) == list(mirror) and len(layer) == len(mirror)
        assert list(layer.items()) == list(mirror.items())
        assert (key in layer) == (key in mirror) and layer.get(key) == mirror.get(key)
    assert base == {f"K-{i}": i for i in range(len(base))}
    for earlier, then in kept:
        assert list(earlier.items()) == list(then.items())


def test_a_key_that_is_gone_cannot_be_removed_again():
    layer = Layer("hypothesis", {"H-1": 1})
    del layer["H-1"]
    with pytest.raises(KeyError):
        del layer["H-1"]
    with pytest.raises(KeyError):
        layer["H-1"]


def _graph(seed: int) -> EpistemicGraph:
    chance = random.Random(seed)
    graph = EpistemicGraph()
    for i in range(8):
        graph = graph.register_assumption(Assumption(
            id=f"A-{i}", statement="a", type=AssumptionType.EMPIRICAL,
            depends_on={f"A-{j}" for j in range(i) if chance.random() < 0.2},
        ))
    for i in range(12):
        graph = graph.register_hypothesis(Hypothesis(
            id=f"H-{i}", statement="h",
            assumptions={f"A-{j}" for j in range(8) if chance.random() < 0.2},
            depends_on={f"H-{j}" for j in range(i) if chance.random() < 0.2},
        ))
    for i in range(30):
        graph = graph.register_prediction(Prediction(
            id=f"P-{i}", observable="o", predicted=1,
            hypothesis_ids={f"H-{j}" for j in range(12) if chance.random() < 0.15},
            conditional_on={f"A-{j}" for j in range(8) if chance.random() < 0.1},
        ))
    return graph


def _linking(graph, resource: str, identifier: str) -> set:
    return {
        (owner, owner_id, name)
        for owner, attr in COLLECTIONS.items()
        for owner_id, entity in getattr(graph, attr).items()
        for name, kind, other in outgoing(owner, entity)
        if (kind, other) == (resource, identifier)
    }


def _assert_referrers(graph) -> None:
    for resource in ("hypothesis", "assumption"):
        for identifier in getattr(graph, COLLECTIONS[resource]):
            assert graph.referrers(resource, identifier) == _linking(graph, resource, identifier)


@pytest.mark.parametrize("seed", range(10))
def test_referrers_are_the_records_that_link_here(seed):
    graph = _graph(seed)
    chance = random.Random(seed)
    _assert_referrers(graph)
    for i in chance.sample(range(30), 10):
        graph = graph.update_prediction(Prediction(
            id=f"P-{i}", observable="o", predicted=2,
            hypothesis_ids={f"H-{chance.randrange(12)}"},
        ))
        _assert_referrers(graph)
    for i in chance.sample(range(30), 3):
        graph = graph.remove_prediction(f"P-{i}")
        _assert_referrers(graph)


def test_a_path_is_traced_back_to_where_it_started():
    points = reverse("hypothesis_ids.depends_on*:status", "prediction")
    assert [sorted(point.kinds) for point in points] == [["prediction"], ["hypothesis"], ["hypothesis"]]
    assert [sorted(point.fields) for point in points] == [
        ["hypothesis_ids"], ["depends_on"], ["depends_on", "status"],
    ]
    assert [step.field for step in parse("~hypothesis_ids.tested_by")] == ["hypothesis_ids", "tested_by"]


def test_records_are_numbered_in_the_order_they_were_registered():
    graph = EpistemicGraph()
    for i in range(1, 4):
        graph = graph.register_prediction(Prediction(id=f"P-{i}", observable="o", predicted=1))
    graph = graph.register_observation(Observation(
        id="O-1", description="d", value=1, date=date(2026, 1, 1), predictions={"P-1"},
    ))
    assert [graph.predictions[f"P-{i}"].sequence for i in range(1, 4)] == [1, 2, 3]
    assert graph.observations["O-1"].sequence == 4

    graph = graph.remove_observation("O-1").register_prediction(Prediction(id="P-4", observable="o", predicted=1))
    rebuilt = EpistemicGraph(**{attr: dict(getattr(graph, attr)) for attr in COLLECTIONS.values()})
    after = rebuilt.register_prediction(Prediction(id="P-5", observable="o", predicted=1))

    # The place of a record that was removed is not given out again.
    assert graph.predictions["P-4"].sequence == 5
    assert after.predictions["P-5"].sequence == 6


def test_referrers_stay_right_as_changes_pile_up():
    graph = _graph(3)
    chance = random.Random(3)
    _assert_referrers(graph)
    for step in range(120):
        i = chance.randrange(60)
        if f"P-{i}" in graph.predictions and chance.random() < 0.2:
            graph = graph.remove_prediction(f"P-{i}")
        elif f"P-{i}" in graph.predictions:
            graph = graph.update_prediction(Prediction(
                id=f"P-{i}", observable="o", predicted=2,
                hypothesis_ids={f"H-{chance.randrange(12)}"},
                conditional_on={f"A-{chance.randrange(8)}"} if chance.random() < 0.5 else set(),
            ))
        else:
            graph = graph.register_prediction(Prediction(
                id=f"P-{i}", observable="o", predicted=1, hypothesis_ids={f"H-{chance.randrange(12)}"},
            ))
        if step % 7 == 0:
            _assert_referrers(graph)
    _assert_referrers(graph)


@pytest.mark.parametrize("seed", range(40))
def test_keys_that_may_differ_include_all_that_do(seed):
    chance = random.Random(seed)
    layers = [Layer("prediction", {f"k{i}": i for i in range(chance.choice([3, 60]))})]
    for step in range(60):
        layer = chance.choice(layers[-4:])
        if chance.random() < 0.4:
            layers.append(layer.copy())
        key = f"k{chance.randrange(80)}"
        if key in layer and chance.random() < 0.4:
            del layer[key]
        else:
            layer[key] = -step
        old, new = chance.choice(layers[-4:]), chance.choice(layers[-4:])
        found = may_differ(old, new)
        assert len(found) == len(set(found))
        assert {key for key in {*old, *new} if old.get(key) != new.get(key)} <= set(found)


@pytest.mark.parametrize("before", [10, 500])
def test_a_change_costs_the_same_after_many_others(monkeypatch, before):
    class Stored(dict):
        """A plain collection, which is not copied however many changes there are."""

    looked_at = []
    monkeypatch.setattr(_layers, "outgoing", lambda *link: looked_at.append(link) or outgoing(*link))
    graph = EpistemicGraph(predictions=Stored()).register_hypothesis(Hypothesis(id="H-1", statement="h"))
    for i in range(before):
        graph = graph.register_prediction(
            Prediction(id=f"P-{i}", observable="o", predicted=1, hypothesis_ids={"H-1"})
        )
        assert len(graph.referrers("hypothesis", "H-1")) == i + 1
    looked_at.clear()
    after = graph.update_prediction(
        Prediction(id="P-3", observable="o", predicted=2, hypothesis_ids={"H-1"})
    )
    assert len(after.referrers("hypothesis", "H-1")) == before
    assert may_differ(graph.predictions, after.predictions) == ["P-3"]
    assert len(looked_at) <= 4
