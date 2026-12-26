"""Several changes in one call: what is saved, what is left out, and what is said about it."""
from __future__ import annotations

import pytest

from episteme.adapters.payload_validator import SchemaPayloadValidator
from episteme.controlplane.factory import build_gateway
from episteme.controlplane.gateway import Mutation
from episteme.controlplane.seen import Seen
from episteme.epistemic.graph import EpistemicGraph


def make(**options):
    return build_gateway(EpistemicGraph(), payload_validator=SchemaPayloadValidator(), **options)


@pytest.fixture
def gw():
    return make(agent_id="ann", agent_rules=True)


def register(resource, identifier, **fields):
    return {"verb": "register", "resource": resource, "id": identifier, "fields": fields}


def idea(identifier="H-1", **fields):
    return register("hypothesis", identifier, statement=f"idea {identifier}", **fields)


def forecast(identifier="P-1", **fields):
    return register("prediction", identifier, **{
        "observable": "y", "predicted": "< 5", "hypothesis_ids": ["H-1"],
        "evidence_kind": "novel_prediction", **fields,
    })


def why(result):
    return {each["id"]: each["why"] for each in result.data["left_out"]}


# ── What is saved ─────────────────────────────────────────────────


def test_what_is_sound_is_saved_and_the_rest_is_named(gw):
    result = gw.apply([idea(), forecast(), forecast("P-2", predicted="< 5%")], together=False)
    assert result.status == "partial" and result.changed
    assert set(gw.graph.predictions) == {"P-1"} and "1 of 3 left out" in result.message
    [left] = result.data["left_out"]
    assert (left["number"], left["verb"], left["resource"], left["id"]) == (3, "register", "prediction", "P-2")
    assert "Leave the unit out" in left["why"]


def test_together_one_fault_stops_everything_and_every_fault_is_named(gw):
    before = gw.graph
    result = gw.apply([idea(), forecast("P-1", nonsense=1), idea("H-2", scope=None, stat="s")])
    assert result.status == "error" and gw.graph is before
    assert "Mutation 2 (register prediction 'P-1')" in result.message
    assert "Mutation 3 (register hypothesis 'H-2')" in result.message


def test_a_reason_that_several_share_is_given_once(gw):
    asked = [register("review", f"R-{n}", prediction="P-1", agrees=True) for n in range(1, 4)]
    refused = gw.apply(asked, together=False)
    assert refused.message.count("not registered") == 1
    assert all(f"'R-{n}'" in refused.message for n in range(1, 4))
    reasons = why(refused)
    assert "not registered" in reasons["R-1"]
    assert reasons["R-2"] == reasons["R-3"] == "the same as number 1"

    kept = gw.apply([idea(), *asked, forecast(predicted="nonsense ±"), idea("H-2")], together=False)
    assert why(kept)["R-3"] == "the same as number 2"


def test_what_is_said_of_several_is_said_once_with_all_their_names(gw):
    ok = gw.apply([
        idea(), forecast("P-1"), forecast("P-2"),
        *({"verb": "register", "resource": "observation", "id": f"O-{n}", "fields": {
            "description": "d", "value": 1, "predictions": [f"P-{n}"]}} for n in (1, 2)),
        *({"verb": "set", "resource": "prediction", "id": f"P-{n}", "fields": {
            "status": "confirmed", "adjudication_rationale": {"text": "t", "evidence_refs": [f"O-{n}"]}}}
          for n in (1, 2)),
    ])
    assert ok.status == "ok", ok.message
    assert "P-1, P-2: it awaits review by someone else" in ok.message
    assert ok.message.count("awaits review") == 1


def test_what_rests_on_something_left_out_is_left_out_too(gw):
    result = gw.apply([idea("H-1", nonsense=1), forecast(), idea("H-2")], together=False)
    assert set(gw.graph.hypotheses) == {"H-2"} and not gw.graph.predictions
    assert why(result)["P-1"] == "it names H-1, left out as number 1"


def test_a_fault_of_its_own_is_named_along_with_what_is_missing(gw):
    result = gw.apply([idea("H-1", nonsense=1), forecast(evidence_kind=None)], together=False)
    assert "evidence_kind" in why(result)["P-1"] and "it names H-1" in why(result)["P-1"]


def test_sending_only_what_was_left_out_completes_it(gw):
    gw.apply([idea("H-1", nonsense=1), forecast(), idea("H-2")], together=False)
    again = gw.apply([idea(), forecast()], together=False)
    assert again.status == "ok" and "left_out" not in again.data
    assert set(gw.graph.hypotheses) == {"H-1", "H-2"} and set(gw.graph.predictions) == {"P-1"}


def test_if_nothing_is_sound_that_is_an_error(gw):
    result = gw.apply([idea("H-1", nonsense=1), forecast()], together=False)
    assert result.status == "error" and not result.changed and len(why(result)) == 2


def test_a_dry_run_says_what_would_be_left_out(gw):
    result = gw.apply([idea(), forecast("P-2", nonsense=1)], together=False, dry_run=True)
    assert result.status == "partial" and not result.changed and not gw.graph.hypotheses
    assert result.message.startswith("Dry run, nothing was saved")


# ── Invariants ────────────────────────────────────────────────────


def separate_groups():
    return [
        idea(), register("independence_group", "G-1", label="a"),
        register("independence_group", "G-2", label="b"),
        forecast("P-1", independence_group="G-1"), forecast("P-2", independence_group="G-2"),
    ]


def test_an_entry_that_breaks_an_invariant_is_left_out(gw):
    result = gw.apply([*separate_groups(), idea("H-2")], together=False)
    assert result.status == "partial" and set(why(result)) == {"P-2"}
    assert "CRITICAL" in why(result)["P-2"]
    assert set(gw.graph.predictions) == {"P-1"} and "H-2" in gw.graph.hypotheses


def test_entries_that_are_only_valid_together_are_saved_together(gw):
    separation = register("pairwise_separation", "S-1", group_a="G-1", group_b="G-2", basis="two labs")
    result = gw.apply([*separate_groups(), separation], together=False)
    assert result.status == "ok" and set(gw.graph.predictions) == {"P-1", "P-2"}


# ── What nobody has seen ──────────────────────────────────────────


def test_what_takes_the_place_of_something_may_come_later(gw):
    ok = gw.apply([idea(), {"verb": "set", "resource": "hypothesis", "identifier": "H-1",
                            "status": "revised", "superseded_by": "H-2"}, idea("H-2")])
    assert ok.status == "ok", ok.message
    alone = gw.apply([{"verb": "set", "resource": "hypothesis", "identifier": "H-1",
                       "superseded_by": "H-9"}])
    assert alone.status == "BLOCKED" and "H-9" in alone.message


def test_a_conflict_costs_one_entry_and_shows_what_is_there():
    seen = Seen()
    gw = make(agent_id="ann", agent_rules=True, seen=seen)
    gw.apply([idea("H-1", notes="mine"), idea("H-2")])
    gw.adopt(gw.graph.update(_noted(gw.graph.hypotheses["H-1"], "by someone else")))
    change = {"verb": "set", "resource": "hypothesis", "id": "H-1", "fields": {"notes": "later"}}
    result = gw.apply([change, idea("H-3")], together=False)
    assert result.status == "partial" and "H-3" in gw.graph.hypotheses
    [left] = result.data["left_out"]
    assert left["now"] == {"H-1": {"notes": "by someone else"}}
    assert gw.apply([change], together=False).status == "ok"    # having seen it


def test_alone_or_together_a_conflict_is_called_one():
    gw = make(agent_id="ann", agent_rules=True, seen=Seen())
    gw.adopt(EpistemicGraph().register(_noted(_hypothesis(), "someone else's")))
    change = {"verb": "set", "resource": "hypothesis", "id": "H-1", "fields": {"notes": "later"}}
    result = gw.apply([change, idea("H-3")])
    assert result.status == "conflict" and "H-3" not in gw.graph.hypotheses
    assert result.data == {"now": {"H-1": {"notes": "someone else's"}}}


def _hypothesis():
    from episteme.epistemic.model import Hypothesis
    return Hypothesis(id="H-1", statement="s")


def _noted(hypothesis, notes):
    from dataclasses import replace
    return replace(hypothesis, notes=notes)


# ── What an entry can look like ───────────────────────────────────


@pytest.mark.parametrize("entry", [
    {"verb": "register", "resource": "hypothesis", "payload": {"id": "H-1", "statement": "s"}},
    {"verb": "register", "resource": "hypothesis", "fields": {"id": "H-1", "statement": "s"}},
    {"verb": "register", "resource": "hypothesis", "id": "H-1", "payload": {"statement": "s"}},
    {"verb": "register", "resource": "hypothesis", "identifier": "H-1", "statement": "s"},
    {"verb": "register", "resource": "hypothesis", "id": "H-1", "payload": {"id": "H-1", "statement": "s"}},
])
def test_the_id_and_the_fields_are_found_wherever_they_are(gw, entry):
    assert gw.apply([entry]).status == "ok"
    assert gw.graph.hypotheses["H-1"].statement == "s"


@pytest.mark.parametrize("entry, says", [
    ({"resource": "hypothesis", "fields": {}}, "'verb'"),
    ("register hypothesis", "as an object"),
    ({"verb": "register", "resource": "hypothesis", "fields": ["statement"]}, "'fields'"),
    ({"verb": "register", "resource": "hypothesis", "id": "H-1", "fields": {"id": "H-2"}}, "given twice"),
    ({"verb": "register", "resource": "hypothesis", "fields": {"statement": "a"}, "statement": "b"}, "statement is given twice"),
    ({"verb": "register", "resource": "hypothesis", "text": "s"}, "no field 'text'"),
    ({"verb": "register", "statement": "s"}, "Unknown resource"),
    ({"verb": "retract", "resource": "hypothesis", "id": "H-1"}, "Unknown verb"),
    ({"verb": "transition", "resource": "hypothesis", "id": "H-1", "to": "retracted"}, "takes status, not to"),
    ({"verb": "remove", "resource": "hypothesis", "id": "H-1", "reason": "r"}, "not reason"),
])
def test_an_entry_that_makes_no_sense_says_why(gw, entry, says):
    result = gw.apply([entry])
    assert result.status == "error" and says in result.message, result.message


def test_a_review_and_a_run_can_be_part_of_a_batch():
    ann, ben = make(agent_id="ann", agent_rules=True), make(agent_id="ben", agent_rules=True)
    assert ann.apply([
        idea(), forecast(), register("analysis", "AN-1", path="a.py"),
        {"verb": "record_run", "id": "AN-1", "result": 3, "description": "Low", "predictions": ["P-1"]},
        {"verb": "set", "resource": "prediction", "id": "P-1", "fields": {
            "status": "confirmed",
            "adjudication_rationale": {"text": "below 5", "evidence_refs": ["OBS-low"]}}},
    ], together=False).status == "ok"
    assert ann.graph.analyses["AN-1"].last_result == 3
    ben.adopt(ann.graph)
    result = ben.apply([
        {"verb": "review", "id": "P-1", "agrees": True, "note": "Recomputed it"},
        {"verb": "review", "id": "H-1", "agrees": False, "note": "Says nothing about winter"},
    ], together=False)
    assert result.status == "ok" and set(ben.graph.reviews) == {"R-P-1", "R-H-1"}


def test_a_run_is_saved_with_what_it_showed_or_left_out_whole(gw):
    run = {"verb": "record_run", "id": "AN-1", "result": 3, "observations": [
        {"description": "one", "value": 1}, {"description": "two", "value": 2, "predictions": ["P-404"]},
    ]}
    result = gw.apply([register("analysis", "AN-1", path="a.py"), run], together=False)
    assert result.status == "partial" and set(why(result)) == {"AN-1"}
    assert gw.graph.analyses["AN-1"].last_result is None and not gw.graph.observations


def test_a_result_alone_is_refused_in_a_batch_as_well(gw):
    result = gw.apply([
        register("analysis", "AN-1", path="a.py"), Mutation("record_result", "analysis", "AN-1", {"result": 1}),
    ], together=False)
    assert "Use record_run" in why(result)["AN-1"]
