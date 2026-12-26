"""Finding entities by the words in them."""
from __future__ import annotations

import pytest

from .test_gateway_contract import make, ok


@pytest.fixture
def gw():
    gateway = make()
    ok(gateway.register("hypothesis", {"id": "H-1", "statement": "Catalyst X increases yield"}))
    ok(gateway.register("hypothesis", {"id": "H-2", "statement": "Heat does", "notes": "not the CATALYST"}))
    ok(gateway.register("prediction", {
        "id": "P-1", "observable": "yield", "predicted": 1, "hypothesis_ids": ["H-1"], "tags": ["lab b"],
    }))
    return gateway


def found(gw, text, resource=None):
    return [item["id"] for item in ok(gw.search(text, resource)).data["items"]]


@pytest.mark.parametrize("text, ids", [
    ("catalyst", ["H-1", "H-2"]),
    ("yield CATALYST", ["H-1"]),      # both words, in any order
    ("lab", ["P-1"]),
    ("H-1", ["H-1"]),                  # and not what refers to it
    ("catal", ["H-1", "H-2"]),
    ("yield nothing", []),
    ("active", []),                    # a status is for filters
])
def test_every_word_has_to_occur(gw, text, ids):
    assert found(gw, text) == ids


def test_a_very_short_word_has_to_stand_alone(gw):
    ok(gw.register("hypothesis", {"id": "H-3", "statement": "The data say that Ta fits"}))
    ok(gw.register("hypothesis", {"id": "H-4", "statement": "The statement on data"}))
    ok(gw.register("hypothesis", {"id": "H-5", "statement": "水质很好"}))
    assert found(gw, "ta") == ["H-3"]
    [item] = ok(gw.search("Ta")).data["items"]
    assert "that Ta fits" in item["text"]
    assert found(gw, "质很") == ["H-5"]      # no spaces to stand between


def test_what_episteme_keeps_track_of_itself_is_not_searched(gw):
    ok(gw.register("observation", {
        "id": "O-1", "description": "d", "value": 1, "date": "2026-01-01", "predictions": ["P-1"]}))
    ok(gw.set("prediction", "P-1", {"status": "confirmed", "observed": 1}))
    ok(gw.remove("observation", "O-1"))
    assert gw.graph.predictions["P-1"].withdrawn_observations == {"O-1"}
    assert found(gw, "O-1") == []


def test_matches_are_in_order(gw):
    ok(gw.register("hypothesis", {"id": "H-0", "statement": "another catalyst"}))
    assert found(gw, "catalyst") == ["H-0", "H-1", "H-2"]


def test_one_kind_only(gw):
    assert found(gw, "yield", "prediction") == ["P-1"]
    assert gw.search("x", "nope").status == "error"
    assert gw.search("  ").status == "error"


def test_it_says_where(gw):
    [_, item] = ok(gw.search("catalyst")).data["items"]
    assert item == {
        "resource": "hypothesis", "id": "H-2", "status": "active",
        "field": "notes", "text": "not the CATALYST",
    }
    ok(gw.register("parameter", {"id": "PAR-1", "name": "n", "value": 1, "notes": "a " * 90 + "needle\nhere" + " b" * 90}))
    [item] = ok(gw.search("needle")).data["items"]
    assert item["text"].startswith("…a a") and "needle here b" in item["text"] and len(item["text"]) < 140


def test_a_match_in_the_id_shows_what_the_entry_says(gw):
    ok(gw.register("hypothesis", {"id": "H-oxygen", "statement": "Algae use it up"}))
    [item] = ok(gw.search("oxygen")).data["items"]
    assert (item["field"], item["text"]) == ("id", "Algae use it up")
    ok(gw.set("hypothesis", "H-oxygen", {"notes": "The oxygen, that is"}))
    [item] = ok(gw.search("oxygen")).data["items"]
    assert (item["field"], item["text"]) == ("notes", "The oxygen, that is")


def test_the_reason_for_a_verdict_is_searched(gw):
    ok(gw.set("prediction", "P-1", {"adjudication_rationale": {"text": "blinded twice"}}))
    [item] = ok(gw.search("blinded")).data["items"]
    assert (item["id"], item["field"]) == ("P-1", "adjudication_rationale")
