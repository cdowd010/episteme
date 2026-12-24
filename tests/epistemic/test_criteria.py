"""What a prediction claims, in a form that can be checked against the outcome."""
from __future__ import annotations

from datetime import date
import json

import pytest

from episteme.epistemic.criteria import (
    as_range,
    describe_predicted,
    observed_conflict,
    outcome,
    read_predicted,
)
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.model import Observation, Prediction
from episteme.epistemic.types import ObservationStatus


# ── Reading what was predicted ────────────────────────────────────


@pytest.mark.parametrize("text, stored", [
    ("< 0.03", {"below": 0.03}),
    ("<=0.03", {"at_most": 0.03}),
    ("≤ 0.03", {"at_most": 0.03}),
    ("> 0.8", {"above": 0.8}),
    ("≥ 0.8", {"at_least": 0.8}),
    ("Less than 5", {"below": 5}),
    ("at most 2", {"at_most": 2}),
    ("up to 10", {"at_most": 10}),
    ("more than  1e3", {"above": 1000.0}),
    ("at least -0.5", {"at_least": -0.5}),
    ("between 0.1 and 0.2", {"at_least": 0.1, "at_most": 0.2}),
    ("0.1 to 0.2", {"at_least": 0.1, "at_most": 0.2}),
    ("from -1 to 1", {"at_least": -1, "at_most": 1}),
    ("0.1–0.2", {"at_least": 0.1, "at_most": 0.2}),
    ("[0.1, 0.2]", {"at_least": 0.1, "at_most": 0.2}),
])
def test_a_range_written_as_text_is_stored_as_one(text, stored):
    reading = read_predicted(text)
    assert reading.predicted == stored and reading.uncertainty is None
    assert reading.note == f"read {text!r} as {json.dumps(stored)}"


def test_a_number_with_its_uncertainty_is_stored_as_both():
    for text in ("0.15 ± 0.01", "0.15 +/- 0.01", "0.15+-0.01"):
        reading = read_predicted(text)
        assert (reading.predicted, reading.uncertainty) == (0.15, 0.01)
    assert read_predicted("0.15 ± 0.01", 0.01).uncertainty == 0.01


def test_a_number_written_as_text_is_a_number():
    assert read_predicted("42").predicted == 42
    assert read_predicted(" 0.15 ").predicted == 0.15


def test_text_that_is_no_claim_on_a_number_is_kept_and_said_to_be_uncheckable():
    for text in ("goes up", "mostly green", "3D structure"):
        reading = read_predicted(text)
        assert reading.predicted == text
        assert "no verdict can be checked" in reading.note


def test_other_values_are_kept_as_they_are():
    for value in (0.15, 3, True, None, {"mean": 1}, [1, 2]):
        reading = read_predicted(value, 0.1 if value == 0.15 else None)
        assert reading.predicted == value and reading.note is None


@pytest.mark.parametrize("given, stored", [
    ({"between": [0.1, 0.2]}, {"at_least": 0.1, "at_most": 0.2}),
    ({"below": "0.03"}, {"below": 0.03}),
    ({"above": 0, "at_most": 1}, {"above": 0, "at_most": 1}),
    ({"at_least": 1, "at_most": 1}, {"at_least": 1, "at_most": 1}),
])
def test_a_range_can_be_given_in_its_own_terms(given, stored):
    assert read_predicted(given).predicted == stored


@pytest.mark.parametrize("given, uncertainty, phrase", [
    ({"below": 1, "at_most": 2}, None, "one upper bound"),
    ({"above": 1, "at_least": 2}, None, "one lower bound"),
    ({"above": 2, "below": 1}, None, "Nothing can be"),
    ({"above": 1, "below": 1}, None, "Nothing can be"),
    ({"at_least": 1, "below": 1}, None, "Nothing can be"),
    ({"below": "x"}, None, "has to be a number"),
    ({"below": True}, None, "has to be a number"),
    ({"between": [1]}, None, "two numbers"),
    ({"between": [1, 2], "below": 3}, None, "on its own"),
    ({"below": 1, "foo": 2}, None, "not .'foo'."),
    ("< 0.03", 0.01, "needs no predicted_uncertainty"),
    ({"below": 0.03}, 0.01, "needs no predicted_uncertainty"),
    ("0.15 ± 0.01", 0.02, "Give it once"),
    ("1 ± -1", None, "cannot be negative"),
])
def test_a_malformed_claim_is_refused_with_a_reason(given, uncertainty, phrase):
    with pytest.raises(ValueError, match=phrase):
        read_predicted(given, uncertainty)


def test_only_bounds_with_numbers_make_a_range():
    assert as_range({"below": 0.03}) == {"below": 0.03}
    for value in ({}, {"below": "x"}, {"below": 1, "note": "n"}, 0.03, "< 0.03"):
        assert as_range(value) is None


@pytest.mark.parametrize("value, uncertainty, shown", [
    ({"below": 0.03}, None, "< 0.03"),
    ({"at_least": 0.8}, None, "≥ 0.8"),
    ({"at_least": 0.1, "at_most": 0.2}, None, "between 0.1 and 0.2"),
    ({"above": 0, "at_most": 1}, None, "> 0 and ≤ 1"),
    (0.15, 0.01, "0.15 ± 0.01"),
    (0.0, None, "0.0"),
    (True, None, "True"),
    ("goes up", None, "goes up"),
])
def test_a_claim_is_shown_as_people_write_it(value, uncertainty, shown):
    assert describe_predicted(value, uncertainty) == shown


# ── Comparing it with what was observed ───────────────────────────


def claim(predicted, observed, **fields):
    return outcome(Prediction("P-1", "y", predicted, observed=observed, **fields))


@pytest.mark.parametrize("predicted, observed, uncertainty, met", [
    ({"below": 0.03}, 0.02, None, True),
    ({"below": 0.03}, 0.041, None, False),
    ({"below": 0.03}, 0.03, None, False),
    ({"at_most": 0.03}, 0.03, None, True),
    ({"above": 0.8}, 0.8, None, False),
    ({"at_least": 0.8}, 0.8, None, True),
    ({"at_least": 0.1, "at_most": 0.2}, 0.15, 0.01, True),
    ({"at_least": 0.1, "at_most": 0.2}, 0.25, 0.01, False),
    ({"below": 0.03}, 0.029, 0.002, None),
    ({"below": 0.03}, 0.025, 0.005, None),
    ({"below": 0.03}, 0.035, 0.005, False),
    ({"at_most": 0.03}, 0.035, 0.005, None),
])
def test_a_range_is_met_when_the_observed_value_and_its_uncertainty_lie_in_it(
    predicted, observed, uncertainty, met,
):
    result = claim(predicted, observed, observed_uncertainty=uncertainty)
    assert result.met is met
    assert describe_predicted(predicted) in result.text


def test_numbers_agree_near_each_other_and_disagree_far_apart():
    near = claim(0.15, 0.16, predicted_uncertainty=0.01)
    between = claim(0.15, 0.175, predicted_uncertainty=0.01)
    far = claim(0.15, 0.3, predicted_uncertainty=0.01)
    assert (near.met, between.met, far.met) == (True, None, False)
    assert "15.0 combined uncertainties apart" in far.text


def test_yes_or_no_is_met_when_it_came_out_that_way():
    assert claim(True, True).met is True
    assert claim(True, False).met is False and "opposites" in claim(True, False).text


@pytest.mark.parametrize("predicted, observed", [
    ("goes up", 1.0),
    ({"below": 0.03}, None),
    ({"below": 0.03}, "low"),
    (0.15, 0.16),           # numbers without any uncertainty
    (True, 1),
])
def test_what_cannot_be_compared_has_no_outcome(predicted, observed):
    assert claim(predicted, observed) is None


def test_observed_has_to_lie_among_the_observations_it_is_drawn_from():
    graph = EpistemicGraph().register_prediction(Prediction("P-1", "y", {"below": 1}))
    for oid, value in (("O-1", 0.40), ("O-2", 0.42), ("O-3", 9.0)):
        graph = graph.register_observation(Observation(
            oid, "d", value, date(2026, 1, 1), uncertainty=0.01, predictions={"P-1"},
        ))
    graph = graph.transition_observation("O-3", ObservationStatus.RETRACTED)

    def conflict(observed, uncertainty=0.01):
        prediction = Prediction(
            "P-1", "y", {"below": 1}, observed=observed, observed_uncertainty=uncertainty,
            observations={"O-1", "O-2", "O-3"},
        )
        return observed_conflict(graph, prediction)

    assert conflict(0.41) is None and conflict(0.4) is None
    assert conflict(None) is None and conflict("low") is None
    said = "the evidence says 0.4 ± 0.01, 0.42 ± 0.01"
    assert conflict(9.0) == f"observed is 9.0, but {said}"
    assert conflict(0.432) == f"observed is 0.432, but {said}"
    # Two of them together can be a bit more precise than each, or as far off as they are apart.
    assert conflict(0.41, 0.0071) is None and conflict(0.41, 0.02) is None
    assert conflict(0.41, 0.001) == f"observed_uncertainty is 0.001, but {said}"
    assert conflict(0.41, 0.5) == f"observed_uncertainty is 0.5, but {said}"
    assert conflict(0.41, None) == f"no observed_uncertainty is given, but {said}"
