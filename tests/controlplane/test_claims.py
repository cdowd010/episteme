"""Predictions whose verdict can be checked: how they are read, and what follows."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.epistemic.graph import EpistemicGraph
from episteme.views.evidence import evidence_summary
from episteme.controlplane.validate import ProjectValidator
from episteme.views.markdown import MarkdownRenderer


def session(**options):
    client = ep.connect(graph=EpistemicGraph(), raise_on_error=False, **options)
    client.register_hypothesis("H-1", "Label smoothing improves calibration")
    client.register_analysis("AN-1", path="train.py")
    return client


def run(client, value, uncertainty=0.002):
    """Record a run that bears on P-1, and return the observation's ID."""
    result = client.record_run(
        "AN-1", value, description="ECE over 3 seeds", uncertainty=uncertainty,
        predictions=["P-1"], git_sha="abc1234",
    )
    assert result.status == "ok", result.message
    return result.data[1].id


def decide(client, status, observed, oid, uncertainty=0.002):
    return client.set_prediction(
        "P-1", status=status, observed=observed, observed_uncertainty=uncertainty,
        adjudication_rationale={"text": "as measured", "evidence_refs": [oid]},
    )


# ── Reading the claim ─────────────────────────────────────────────


def test_a_claim_written_as_text_is_stored_as_a_range_and_the_reply_says_so():
    client = session()
    result = client.register_prediction("P-1", "ECE", "< 0.03", hypothesis_ids=["H-1"])
    assert result.status == "ok"
    assert result.data.predicted == {"below": 0.03}
    assert """read '< 0.03' as {"below": 0.03}""" in result.message


def test_a_number_with_its_uncertainty_fills_in_both():
    client = session()
    result = client.register_prediction("P-1", "ECE", "0.03 ± 0.005")
    assert (result.data.predicted, result.data.predicted_uncertainty) == (0.03, 0.005)


def test_a_claim_that_cannot_be_checked_is_kept_and_the_reply_says_so():
    client = session()
    result = client.register_prediction("P-1", "trend", "goes down")
    assert result.status == "ok" and result.data.predicted == "goes down"
    assert "no verdict can be checked" in result.message
    assert "no verdict" not in client.register_prediction("P-2", "x", 0.5).message


def test_a_malformed_claim_is_refused_and_nothing_is_recorded():
    client = session()
    result = client.register_prediction("P-1", "ECE", {"above": 2, "below": 1})
    assert result.status == "error" and "Nothing can be > 2 and < 1" in result.message
    assert "P-1" not in client.gateway.graph.predictions


def test_a_range_cannot_also_have_an_uncertainty():
    client = session()
    client.register_prediction("P-1", "ECE", 0.03, predicted_uncertainty=0.005)
    assert "needs no predicted_uncertainty" in client.set_prediction("P-1", predicted="< 0.03").message
    result = client.set_prediction("P-1", predicted="< 0.03", predicted_uncertainty=None)
    assert result.status == "ok"
    assert (result.data.predicted, result.data.predicted_uncertainty) == ({"below": 0.03}, None)
    assert "needs no" in client.set_prediction("P-1", predicted_uncertainty=0.01).message


def test_claims_are_read_in_a_batch_and_on_replay():
    client = session()
    result = client.apply([{"verb": "register", "resource": "prediction", "payload": {
        "id": "P-1", "observable": "ECE", "predicted": "at least 3"}}])
    assert result.status == "ok" and "P-1: read 'at least 3'" in result.message
    assert client.gateway.unsaved[-1].payload["predicted"] == {"at_least": 3}


# ── Verdicts against the claim ────────────────────────────────────


@pytest.fixture(params=["< 0.03", {"between": [0, 0.03]}])
def agent(request):
    client = session(agent_id="bot", agent_rules=True)
    client.register_prediction(
        "P-1", "ECE", request.param, hypothesis_ids=["H-1"], evidence_kind="novel_prediction")
    return client


def test_an_agent_cannot_confirm_what_the_outcome_does_not_meet(agent):
    oid = run(agent, 0.041)
    result = decide(agent, "confirmed", 0.041, oid)
    assert result.status == "error"
    assert "P-1 cannot be confirmed: observed 0.041 ± 0.002 is outside" in result.message
    assert "Set it to refuted" in result.message
    assert decide(agent, "refuted", 0.041, oid).status == "ok"


def test_an_agent_cannot_refute_what_the_outcome_meets(agent):
    oid = run(agent, 0.02)
    result = decide(agent, "refuted", 0.02, oid)
    assert result.status == "error" and "Set it to confirmed" in result.message
    assert decide(agent, "confirmed", 0.02, oid).status == "ok"


def test_what_is_too_close_to_call_is_left_to_the_agent(agent):
    oid = run(agent, 0.029)
    assert decide(agent, "confirmed", 0.029, oid).status == "ok"


def test_an_agent_cannot_quote_another_value_than_was_observed(agent):
    oid = run(agent, 0.041)
    result = decide(agent, "confirmed", 0.02, oid)
    assert result.status == "error"
    assert "observed is 0.02, but the evidence says 0.041 ± 0.002" in result.message
    assert decide(agent, "refuted", 0.041, oid).status == "ok"
    result = agent.set_prediction("P-1", observed=0.02)
    assert result.status == "error" and "the evidence says 0.041" in result.message


def test_an_agent_is_held_to_numbers_as_well_as_ranges():
    agent = session(agent_id="bot", agent_rules=True)
    agent.register_prediction("P-1", "yield", 0.15, predicted_uncertainty=0.01, hypothesis_ids=["H-1"],
                              evidence_kind="novel_prediction")
    oid = run(agent, 0.30, uncertainty=0.01)
    assert "combined uncertainties apart" in decide(agent, "confirmed", 0.30, oid, 0.01).message


def test_a_person_is_warned_instead():
    person = session(agent_id="ada")
    person.register_prediction("P-1", "ECE", "< 0.03", hypothesis_ids=["H-1"])
    oid = run(person, 0.041)
    result = decide(person, "confirmed", 0.041, oid)
    assert result.status == "ok"
    assert any(
        f.message == "confirmed prediction, but observed 0.041 ± 0.002 is outside the "
        "predicted < 0.03" for f in result.findings
    )


# ── Showing it ────────────────────────────────────────────────────


def test_the_claim_and_how_it_came_out_are_shown_as_people_write_them():
    person = session()
    person.register_prediction("P-1", "ECE", "< 0.03", hypothesis_ids=["H-1"])
    decide(person, "refuted", 0.041, run(person, 0.041))
    graph = person.gateway.graph
    detail = evidence_summary(graph, "H-1").predictions[0]
    assert detail.claim == "< 0.03" and detail.outcome.met is False
    pages = {page.name: page.content for page in MarkdownRenderer(ProjectValidator()).render(graph)}
    assert "| P-1 | ECE | &lt; 0.03 | 0.041 ± 0.002 | refuted |" in pages["predictions.md"]
