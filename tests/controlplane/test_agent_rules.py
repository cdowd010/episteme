"""What an agent is refused, and what it can do instead."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.client import EpistemeClientError
from episteme.epistemic.graph import EpistemicGraph

NOVEL = {"hypothesis_ids": ["H-1"], "evidence_kind": "novel_prediction"}


@pytest.fixture
def agent():
    """An agent's session: a prediction with one observation, and an open one."""
    client = ep.connect(graph=EpistemicGraph(), agent_id="bot", agent_rules=True)
    gateway = client.gateway
    for resource, fields in (
        ("hypothesis", {"id": "H-1", "statement": "h"}),
        ("prediction", {"id": "P-1", "observable": "y", "predicted": 1, **NOVEL}),
        ("prediction", {"id": "P-2", "observable": "z", "predicted": 1, **NOVEL}),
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


def test_a_verdict_takes_what_was_observed_from_the_evidence_it_cites(agent):
    agent.record_run("AN-1", 1.0, {
        "id": "O-2", "description": "d", "uncertainty": 0.1, "predictions": ["P-1"]})
    verdict = {"status": "confirmed", "adjudication_rationale": {"text": "t", "evidence_refs": ["O-2"]}}
    result = agent.set("prediction", "P-1", verdict)
    assert result.status == "ok" and "took observed 1.0 ± 0.1 from the evidence" in result.message
    prediction = agent.graph.predictions["P-1"]
    assert (prediction.observed, prediction.observed_uncertainty) == (1.0, 0.1)
    assert agent.unsaved[-1].payload["observed"] == 1.0
    assert "took observed" not in agent.set("prediction", "P-1", {"notes": "n"}).message


def test_an_uncertainty_left_out_is_taken_from_the_evidence_too(agent):
    agent.record_run("AN-1", 3.0, {
        "id": "O-2", "description": "d", "uncertainty": 5.0, "predictions": ["P-1"]})
    assert agent.set("prediction", "P-1", {
        "status": "inconclusive", "observed": 3.0,
        "adjudication_rationale": {"text": "t", "evidence_refs": ["O-2"]}}).status == "ok"
    assert agent.graph.predictions["P-1"].observed_uncertainty == 5.0


def test_several_observations_have_to_be_put_together_by_the_agent(agent):
    agent.record_run("AN-1", 1.0, {"id": "O-2", "description": "d", "predictions": ["P-1"]})
    both = {"text": "t", "evidence_refs": ["O-1", "O-2"]}
    refused(agent.set("prediction", "P-1", {
        "status": "confirmed", "adjudication_rationale": both}), "observed")
    assert agent.set("prediction", "P-1", {
        "status": "confirmed", "observed": 1.05, "adjudication_rationale": both}).status == "ok"


@pytest.fixture
def predicted(agent):
    """What an agent gets to hear when it decides a prediction of 3 or more, given what it saw."""
    def decide(status, value, uncertainty, **fields):
        pid = f"P-{len(agent.graph.predictions) + 1}"
        agent.register("prediction", {
            "id": pid, "observable": "x", "predicted": ">= 3", **NOVEL, **fields})
        agent.record_run("AN-1", value, {
            "id": f"O-{pid}", "description": "d", "uncertainty": uncertainty, "predictions": [pid]})
        return agent.set("prediction", pid, {"status": status, "adjudication_rationale": {
            "text": "t", "evidence_refs": [f"O-{pid}"]}})
    return decide


def test_a_prediction_that_failed_is_refuted_and_nothing_milder(predicted):
    for status in ("confirmed", "stressed", "inconclusive"):
        assert refused(predicted(status, 1, 0.1), f"cannot be {status}", "Set it to refuted")
    assert predicted("refuted", 1, 0.1).status == "ok"


def test_stressed_is_for_what_was_said_beforehand_to_count_as_that(predicted):
    tension = {"stress_criteria": "between 1 and 3"}
    refused(predicted("confirmed", 1, 0.1, **tension), "or to stressed if its stress_criteria")
    assert predicted("stressed", 1, 0.1, **tension).status == "ok"


def test_what_the_evidence_cannot_tell_is_inconclusive(predicted):
    assert not [f for f in predicted("inconclusive", 2.9, 5).findings if "too close" in f.message]
    result = predicted("refuted", 2.9, 5)
    assert result.status == "ok"
    assert any("'inconclusive' is for" in f.message for f in result.findings)
    refused(predicted("refuted", 9, 0.1), "Set it to confirmed")


def test_evidence_on_both_sides_can_be_called_inconclusive(agent, predicted):
    refused(predicted("inconclusive", 1, 0.1), "cannot be inconclusive")
    agent.record_run("AN-1", 4, {
        "id": "O-2", "description": "again", "uncertainty": 0.1, "predictions": ["P-3"]})
    assert agent.set("prediction", "P-3", {
        "status": "inconclusive", "observed": 2.5, "observed_uncertainty": 1.5,
        "adjudication_rationale": {"text": "one of each", "evidence_refs": ["O-P-3", "O-2"]},
    }).status == "ok"


def test_of_several_values_the_agent_says_which_one_it_goes_by(agent, predicted):
    refused(predicted("confirmed", {"near": 4, "far": 1}, None), "Say in 'observed' which value")
    verdict = {"status": "confirmed", "adjudication_rationale": {
        "text": "t", "evidence_refs": ["O-P-3"]}}
    refused(agent.set("prediction", "P-3", {**verdict, "observed": 5}), "no value in the evidence")
    refused(agent.set("prediction", "P-3", {**verdict, "observed": 1}), "Set it to refuted")
    assert agent.set("prediction", "P-3", {**verdict, "observed": 4}).status == "ok"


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
        "id": "P-3", "observable": "y", "predicted": 1, "observed": 1, "status": "confirmed", **NOVEL,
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
    for status, phrase in (("confirmed", "it can go to inconclusive or pending"),
                           ("inconclusive", "new evidence")):
        refused(agent.set("prediction", "P-1", {
            "status": status, "adjudication_rationale": {**BECAUSE, "text": "on reflection"}}), phrase)
    agent.record_run("AN-1", 1.0, {"id": "O-2", "description": "d", "predictions": ["P-1"]})
    assert agent.transition("prediction", "P-1", "pending").status == "ok"


def test_a_refutation_can_be_taken_back_if_the_evidence_never_settled_it(predicted, agent):
    assert predicted("refuted", 2.9, 5).status == "ok"
    pid = max(agent.graph.predictions)
    because = {"text": "2.9 ± 5 says nothing", "evidence_refs": [f"O-{pid}"]}
    result = agent.set("prediction", pid, {
        "status": "inconclusive", "adjudication_rationale": because})
    assert result.status == "ok"


# ── Keeping the record ────────────────────────────────────────────


def test_a_prediction_is_fixed_once_it_has_evidence(agent):
    assert agent.set("prediction", "P-2", {"predicted": 2}).status == "ok"
    refused(agent.set("prediction", "P-1", {"predicted": 2, "refutation_criteria": "r"}),
            "predicted, refutation_criteria", "supersedes")
    refused(agent.set("prediction", "P-2", {"predicted": 3, "observed": 3}), "supersedes")
    refused(agent.remove("prediction", "P-1"), "supersedes")
    assert agent.remove("prediction", "P-2").status == "ok"
    assert agent.register("prediction", {
        "id": "P-3", "observable": "y", "predicted": 2, **NOVEL, "supersedes": "P-1",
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


def test_an_agent_says_whether_the_outcome_was_known(agent):
    fields = {"id": "P-3", "observable": "y", "predicted": 1}
    refused(agent.register("prediction", fields), "novel_prediction", "retrodiction", "fit_consistency")
    assert agent.register("prediction", {**fields, "evidence_kind": "retrodiction"}).status == "ok"
    client = ep.connect(graph=agent.graph, agent_id="bot", agent_rules=True)
    with pytest.raises(EpistemeClientError, match="novel_prediction"):
        client.register_prediction("P-4", "y", 1)
    person = ep.connect(graph=agent.graph, agent_id="ada")
    assert person.register_prediction("P-4", "y", 1).status == "ok"


def test_a_hypothesis_keeps_its_wording_once_a_prediction_of_it_is_decided(agent):
    assert agent.set("hypothesis", "H-1", {"statement": "better"}).status == "ok"
    agent.set("prediction", "P-1", {
        "status": "refuted", "observed": 1.1, "adjudication_rationale": BECAUSE})
    refused(agent.set("hypothesis", "H-1", {"statement": "best"}), "P-1 said something", "superseded_by")
    assert agent.set("hypothesis", "H-1", {"notes": "n"}).status == "ok"
    agent.register("hypothesis", {"id": "H-2", "statement": "best"})
    assert agent.set("hypothesis", "H-1", {"status": "revised", "superseded_by": "H-2"}).status == "ok"


def test_what_would_refute_a_hypothesis_is_fixed_once_it_was_tested(agent):
    assert agent.set("hypothesis", "H-1", {"refutation_criteria": "over 2"}).status == "ok"
    agent.set("prediction", "P-1", {
        "status": "refuted", "observed": 1.1, "adjudication_rationale": BECAUSE})
    for criteria in ("over 9", None):
        refused(agent.set("hypothesis", "H-1", {"refutation_criteria": criteria}),
                "refutation_criteria can no longer be changed")
    person = ep.connect(graph=agent.graph, agent_id="ada").gateway
    result = person.set("hypothesis", "H-1", {"refutation_criteria": "over 9"})
    assert any("It said 'over 2'" in finding.message for finding in result.findings)


def test_a_refutation_is_answered_with_what_the_hypothesis_said_would_refute_it(agent):
    agent.set("hypothesis", "H-1", {"refutation_criteria": "over 2"})
    refuted = {"status": "refuted", "observed": 1.1, "adjudication_rationale": BECAUSE}
    message = agent.set("prediction", "P-1", refuted, dry_run=True).message
    assert "H-1 said this would refute it: 'over 2'" in message and "`fault`" in message
    refuted["adjudication_rationale"] = {**BECAUSE, "fault": "test"}
    result = agent.set("prediction", "P-1", refuted)
    assert "`fault`" not in result.message
    assert "over 2" not in agent.set("prediction", "P-1", {"notes": "n"}).message


def test_what_would_refute_a_hypothesis_can_still_be_added_after_a_test(agent):
    agent.set("prediction", "P-1", {
        "status": "refuted", "observed": 1.1, "adjudication_rationale": BECAUSE})
    result = agent.set("hypothesis", "H-1", {"refutation_criteria": "over 2"})
    assert result.status == "ok" and not result.findings


def test_dropping_an_assumption_after_a_verdict_is_pointed_out(agent):
    agent.register("assumption", {"id": "A-1", "statement": "a", "type": "empirical"})
    agent.set("hypothesis", "H-1", {"assumptions": ["A-1"]})
    agent.set("prediction", "P-1", {
        "status": "refuted", "observed": 1.1, "adjudication_rationale": BECAUSE})
    result = agent.set("hypothesis", "H-1", {"assumptions": []})
    assert result.status == "ok"
    assert any("No longer names A-1" in f.message for f in result.findings)


def test_the_date_of_a_prediction_is_not_the_agents_to_choose(agent):
    fields = {"id": "P-3", "observable": "y", "predicted": 1, "created": "2020-01-01", **NOVEL}
    refused(agent.register("prediction", fields), "created", "retrodiction")
    refused(agent.set("prediction", "P-1", {"created": "2020-01-01"}), "created")


def test_restoring_a_snapshot_is_left_to_a_person(agent):
    refused(agent.restore(EpistemicGraph(), "before"), "Leave it to a person")
