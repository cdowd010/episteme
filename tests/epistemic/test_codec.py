"""Tests for payload conversion and content hashing."""
from __future__ import annotations

from datetime import date, datetime

import pytest

from episteme.epistemic.codec import (
    ENTITY_TYPES,
    build_entity,
    content_hash,
    entity_to_dict,
    is_transportable,
    managed_fields,
    reference_fields,
    serialize_value,
)
from episteme.epistemic.model import AdjudicationRationale

PREDICTION = {"id": "P-1", "observable": "yield", "predicted": 1}


@pytest.mark.parametrize("extra, message", [
    ({"analysis": "AN-1"}, "no field.*analysis"),
    ({"free_params": 2.7}, "free_params: expected a whole number"),
    ({"tier": "A"}, "tier: 'A' is not a valid ConfidenceTier.*'fully_specified'"),
    ({"tags": "abc"}, "tags: expected a list"),
    ({"created": "yesterday"}, "created:"),
    ({"notes": ["a"]}, "notes: expected text"),
    ({"adjudication_rationale": {"txt": "x"}}, "adjudication_rationale: .*no field"),
    ({"adjudication_rationale": {}}, "adjudication_rationale: text: a value is required"),
])
def test_bad_values_are_rejected_naming_the_field(extra, message):
    with pytest.raises((TypeError, ValueError), match=message):
        build_entity("prediction", {**PREDICTION, **extra})


def test_none_means_the_default():
    prediction = build_entity("prediction", {**PREDICTION, "tags": None, "tier": None})
    assert prediction.tags == set()
    assert prediction.tier.value == "fully_specified"


def test_datetime_is_accepted_for_a_date():
    observation = build_entity("observation", {
        "id": "O", "description": "d", "value": 1, "date": datetime(2026, 5, 1, 14, 30),
    })
    assert observation.date == date(2026, 5, 1)


def test_plain_string_rationale_from_an_older_file_still_loads():
    prediction = build_entity("prediction", {**PREDICTION, "adjudication_rationale": "it fit"})
    assert prediction.adjudication_rationale == AdjudicationRationale("it fit")


def test_nested_rationale_round_trips():
    rationale = AdjudicationRationale("it fit", ["doi:1"], "agent-a")
    original = build_entity("prediction", {**PREDICTION, "adjudication_rationale": rationale})
    assert build_entity("prediction", entity_to_dict(original)) == original


def test_array_library_values_become_builtins():
    class FakeArray:
        def tolist(self):
            return [1.0, 2.0]

    assert serialize_value({"x": FakeArray()}) == {"x": [1.0, 2.0]}


@pytest.mark.parametrize("value, ok", [
    ({"a": [1, 2.5, None, True, "x"]}, True), (1 + 2j, False), ([b"raw"], False), ({"a": object()}, False),
])
def test_is_transportable(value, ok):
    assert is_transportable(serialize_value(value)) is ok


def test_content_hash_ignores_ordering_only():
    assert content_hash({"a": {1, 2, 3}, "b": 1}) == content_hash({"b": 1, "a": {3, 2, 1}})
    assert content_hash([1, 2]) != content_hash([2, 1])


def test_every_id_field_is_recognised_as_a_reference():
    assert reference_fields("prediction")["supersedes"] == "prediction"
    assert reference_fields("hypothesis")["parameter_constraints"] == "parameter"
    assert reference_fields("pairwise_separation") == {
        "group_a": "independence_group", "group_b": "independence_group",
        "others": "independence_group",
    }


def test_managed_fields_cover_every_backlink():
    managed = {(r, name) for r in ENTITY_TYPES for name in managed_fields(r)}
    assert managed == {
        ("assumption", "used_in_hypotheses"), ("assumption", "tested_by"),
        ("prediction", "observations"), ("analysis", "hypotheses_covered"),
        ("analysis", "last_result_parameters"), ("objective", "motivates_hypotheses"),
        ("parameter", "used_in_analyses"), ("independence_group", "member_predictions"),
        ("experiment", "observations"), ("prediction", "terms_at_evidence"),
        ("prediction", "grounds"), ("prediction", "withdrawn_observations"), ("prediction", "sequence"),
        ("observation", "sequence"), ("prediction", "review"),
        ("review", "by"), ("review", "replied_by"), ("review", "date"), ("review", "verdict"),
        ("review", "verdict_status"),
    }
