"""What an agent is refused, and what it can do instead."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.epistemic.graph import EpistemicGraph


@pytest.fixture
def agent():
    """An agent's session: a prediction with one observation, and an open one."""
    client = ep.connect(graph=EpistemicGraph(), agent_id="bot", agent_rules=True)
    gateway = client.gateway
    for resource, fields in (
        ("hypothesis", {"id": "H-1", "statement": "h"}),
        ("prediction", {"id": "P-1", "observable": "y", "predicted": 1, "hypothesis_ids": ["H-1"]}),
        ("prediction", {"id": "P-2", "observable": "z", "predicted": 1, "hypothesis_ids": ["H-1"]}),
        ("analysis", {"id": "AN-1", "path": "fit.py"}),
        ("observation", {"id": "O-0", "description": "loose", "value": 1, "date": "2026-01-01"}),
    ):
        assert gateway.register(resource, fields).status == "ok"
    run = {"id": "O-1", "description": "d", "predictions": ["P-1"]}
    assert gateway.record_run("AN-1", 1.1, run, git_sha="abc").status == "ok"
    return gateway


def refused(result, *phrases):
    assert result.status == "error" and not result.changed
    for phrase in phrases:
        assert phrase in result.message
    return True


BECAUSE = {"text": "within error", "evidence_refs": ["O-1"]}


def test_rules_need_someone_to_apply_to():
    with pytest.raises(ValueError, match="agent_id"):
        ep.connect(graph=EpistemicGraph(), agent_rules=True)


def test_people_are_warned_where_agents_are_refused():
    person = ep.connect(graph=EpistemicGraph(), agent_id="ada").gateway
    person.register("prediction", {"id": "P-1", "observable": "y", "predicted": 1, "observed": 2})
    result = person.set("prediction", "P-1", {"predicted": 2})
    assert result.status == "ok"
    assert any("Changed after" in f.message for f in result.findings)


def test_what_a_person_decided_without_a_reason_can_still_be_annotated():
    person = ep.connect(graph=EpistemicGraph()).gateway
    person.register("prediction", {
        "id": "P-1", "observable": "y", "predicted": 1, "observed": 1, "status": "confirmed"})
    agent = ep.connect(graph=person.graph, agent_id="bot", agent_rules=True).gateway
    assert agent.set("prediction", "P-1", {"notes": "n"}).status == "ok"


# ── Deciding ──────────────────────────────────────────────────────


@pytest.mark.parametrize("rationale, phrase", [
    ({}, "Say why"),
    ({"adjudication_rationale": {"text": " ", "evidence_refs": ["O-1"]}}, "Say why"),
    ({"adjudication_rationale": {"text": "t"}}, "cite at least one"),
    ({"adjudication_rationale": {"text": "t", "evidence_refs": ["AN-1"]}}, "(O-1)"),
    ({"adjudication_rationale": {"text": "t", "evidence_refs": ["O-0", "doi:x"]}}, "(O-1)"),
])
@pytest.mark.parametrize("status", ["confirmed", "stressed", "refuted"])
def test_a_verdict_needs_a_reason_and_evidence(agent, status, rationale, phrase):
    refused(agent.set("prediction", "P-1", {"status": status, "observed": 1.1, **rationale}), phrase)


def test_a_verdict_with_both_is_accepted(agent):
    verdict = {"status": "confirmed", "observed": 1.1, "adjudication_rationale": BECAUSE}
    assert agent.set("prediction", "P-1", verdict).status == "ok"
    refused(agent.set("prediction", "P-1", {"adjudication_rationale": None}), "Say why")
    refused(agent.set("prediction", "P-1", {"adjudication_rationale": {"text": "t"}}), "cite")
    assert agent.set("prediction", "P-1", {"notes": "n"}).status == "ok"


def test_changing_the_verdict_needs_a_new_reason(agent):
    agent.set("prediction", "P-1", {
        "status": "confirmed", "observed": 1.1, "adjudication_rationale": BECAUSE})
    refused(agent.transition("prediction", "P-1", "refuted"), "Say why")
    assert agent.set("prediction", "P-1", {
        "status": "refuted", "adjudication_rationale": {**BECAUSE, "text": "too far"},
    }).status == "ok"


def test_a_verdict_without_any_observation_says_what_is_missing(agent):
    refused(agent.set("prediction", "P-2", {
        "status": "confirmed", "observed": 1, "adjudication_rationale": BECAUSE,
    }), "No observation bears on P-2")


def test_a_retracted_observation_is_no_basis(agent):
    agent.transition("observation", "O-1", "retracted")
    refused(agent.set("prediction", "P-1", {
        "status": "confirmed", "observed": 1.1, "adjudication_rationale": BECAUSE,
    }), "No observation bears on P-1")


def test_predictions_cannot_be_registered_as_decided(agent):
    refused(agent.register("prediction", {
        "id": "P-3", "observable": "y", "predicted": 1, "observed": 1, "status": "confirmed",
        "adjudication_rationale": BECAUSE,
    }), "No observation bears on P-3")


def test_what_cannot_be_measured_still_needs_a_reference(agent):
    verdict = {"status": "stressed", "adjudication_rationale": "t"}
    refused(agent.set("prediction", "P-2", {**verdict, "measurement_regime": "unmeasured"}),
            "measurement_regime can no longer")
    agent.set("prediction", "P-2", {"measurement_regime": "unmeasured"})
    refused(agent.set("prediction", "P-2", verdict), "evidence_refs")
    assert agent.set("prediction", "P-2", {
        **verdict, "adjudication_rationale": {"text": "t", "evidence_refs": ["doi:10/x"]},
    }).status == "ok"


def test_a_refutation_stands_until_there_is_something_new(agent):
    agent.set("prediction", "P-1", {
        "status": "refuted", "observed": 1.1, "adjudication_rationale": BECAUSE})
    refused(agent.transition("prediction", "P-1", "pending"), "new evidence")
    agent.record_run("AN-1", 1.0, {"id": "O-2", "description": "d", "predictions": ["P-1"]})
    assert agent.transition("prediction", "P-1", "pending").status == "ok"


# ── Keeping the record ────────────────────────────────────────────


def test_a_prediction_is_fixed_once_it_has_evidence(agent):
    assert agent.set("prediction", "P-2", {"predicted": 2}).status == "ok"
    refused(agent.set("prediction", "P-1", {"predicted": 2, "refutation_criteria": "r"}),
            "predicted, refutation_criteria", "supersedes")
    refused(agent.set("prediction", "P-2", {"predicted": 3, "observed": 3}), "supersedes")
    refused(agent.remove("prediction", "P-1"), "supersedes")
    assert agent.remove("prediction", "P-2").status == "ok"
    assert agent.register("prediction", {
        "id": "P-3", "observable": "y", "predicted": 2, "hypothesis_ids": ["H-1"],
        "supersedes": "P-1",
    }).status == "ok"


def test_a_change_someone_else_made_is_not_held_against_the_agent(agent):
    person = ep.connect(graph=agent.graph, agent_id="ada")
    person.set_prediction("P-1", predicted=2)
    later = ep.connect(graph=person.gateway.graph, agent_id="bot", agent_rules=True).gateway
    assert later.set("prediction", "P-1", {"notes": "n"}).status == "ok"
    refused(later.set("prediction", "P-1", {"predicted": 3}), "supersedes")


def test_a_batch_is_no_way_around_the_rules(agent):
    refused(agent.apply([
        {"verb": "register", "resource": "observation", "payload": {
            "id": "O-2", "description": "d", "value": 5, "date": "2026-01-01",
            "predictions": ["P-2"]}},
        {"verb": "set", "resource": "prediction", "identifier": "P-2", "payload": {"predicted": 5}},
    ]), "Mutation 2", "supersedes")


def test_an_observation_is_fixed_once_it_is_evidence(agent):
    assert agent.set("observation", "O-0", {"value": 2}).status == "ok"
    refused(agent.set("observation", "O-1", {"value": 2}), "value", "retracted")
    refused(agent.set("observation", "O-1", {"predictions": []}), "stays on record")
    refused(agent.set("observation", "O-1", {"predictions": ["P-2"]}), "stays on record")
    refused(agent.remove("observation", "O-1"), "stays on record")
    assert agent.set("observation", "O-1", {"notes": "n", "predictions": ["P-1", "P-2"]}).status == "ok"
    assert agent.transition("observation", "O-1", "retracted").status == "ok"
    assert agent.remove("observation", "O-0").status == "ok"


def test_observations_start_out_as_preliminary(agent):
    fields = {"id": "O-2", "description": "d", "value": 1, "date": "2026-01-01"}
    refused(agent.register("observation", {**fields, "status": "validated"}), "preliminary")
    refused(agent.record_run("AN-1", 1, {**fields, "status": "validated"}), "preliminary")
    assert agent.register("observation", {**fields, "status": "preliminary"}).status == "ok"


def test_a_run_cannot_be_hidden(agent):
    refused(agent.record_analysis_result("AN-1", 2), "record_run")
    refused(agent.remove("analysis", "AN-1"), "has been run")


def test_the_date_of_a_prediction_is_not_the_agents_to_choose(agent):
    fields = {"id": "P-3", "observable": "y", "predicted": 1, "created": "2020-01-01"}
    refused(agent.register("prediction", fields), "created", "retrodiction")
    refused(agent.set("prediction", "P-1", {"created": "2020-01-01"}), "created")


def test_restoring_a_snapshot_is_left_to_a_person(agent):
    refused(agent.restore(EpistemicGraph(), "before"), "Leave it to a person")
