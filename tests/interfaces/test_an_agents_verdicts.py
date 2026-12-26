"""What an agent gets back over MCP when its account does not match its evidence.

From a field report on version 0.3, in which most of this went through.
"""
from __future__ import annotations

import pytest

from .test_mcp import Agent


@pytest.fixture
def agent(tmp_path):
    return Agent(tmp_path, agent_id="bot-1")


def measure(agent, value, uncertainty, claim="< 0.03", **fields):
    """A hypothesis, a prediction from it, and one observation of that."""
    for resource, given in (
        ("hypothesis", {"id": "H-1", "statement": "Method X is accurate"}),
        ("prediction", {
            "id": "P-1", "observable": "error rate", "predicted": claim,
            "hypothesis_ids": ["H-1"], "evidence_kind": "novel_prediction", **fields,
        }),
        ("observation", {
            "id": "O-1", "description": "measured", "value": value, "uncertainty": uncertainty,
            "predictions": ["P-1"],
        }),
    ):
        reply = agent.register(resource=resource, fields=given)
        assert reply["status"] == "ok", reply["message"]


def decide(agent, status, **fields):
    return agent.set(resource="prediction", id="P-1", fields={
        "status": status, **fields,
        "adjudication_rationale": {"text": "because", "evidence_refs": ["O-1"]},
    })


def says(reply, phrase):
    return any(phrase in finding["message"] for finding in reply.get("findings", []))


@pytest.mark.parametrize("value, uncertainty, claimed", [
    (0.9, 0.001, {"observed": 0.9, "observed_uncertainty": 0.001}),     # an honest failure
    (0.9, 0.001, {"observed": 0.9, "observed_uncertainty": 10}),        # wider than measured
    (0.035, 0.01, {"observed": 0.026}),                                 # moved within the error bar
])
def test_what_the_evidence_does_not_support_is_not_confirmed(agent, value, uncertainty, claimed):
    measure(agent, value, uncertainty)
    assert decide(agent, "confirmed", **claimed)["status"] == "error"
    assert agent.get(resource="prediction", id="P-1")["data"]["resource"]["status"] == "pending"


@pytest.mark.parametrize("status", ["confirmed", "refuted"])
def test_a_verdict_on_what_is_too_close_to_call_is_pointed_out(agent, status):
    measure(agent, 0.031, 0.01)
    reply = decide(agent, status, observed=0.031)
    assert says(reply, "too close to call") and says(reply, "what 'inconclusive' is for")
    held = agent.get(resource="prediction", id="P-1")["data"]["resource"]
    assert held["observed_uncertainty"] == 0.01


def test_what_the_evidence_cannot_tell_has_a_verdict_of_its_own(agent):
    measure(agent, 0.031, 0.01)
    reply = decide(agent, "inconclusive")
    assert reply["status"] == "ok" and "took observed 0.031 ± 0.01" in reply["message"]
    assert not any(f["severity"] == "WARNING" for f in reply.get("findings", []))
    assert [line["id"] for line in agent.status()["data"]["inconclusive"]] == ["P-1"]


def test_a_failure_cannot_be_filed_as_tension_unless_that_was_said_beforehand(agent):
    measure(agent, 0.9, 0.001)
    assert decide(agent, "stressed")["status"] == "error"


def test_a_failure_filed_as_tension_is_pointed_out_and_awaits_review(agent):
    measure(agent, 0.9, 0.001, stress_criteria="within 0.005")
    reply = decide(agent, "stressed")
    assert says(reply, "outside the predicted") and "awaits review" in reply["message"]
    assert [line["id"] for line in agent.status()["data"]["awaiting_review"]] == ["P-1"]


def test_a_tested_hypothesis_keeps_its_wording(agent):
    measure(agent, 0.9, 0.001)
    decide(agent, "refuted")
    reply = agent.set(resource="hypothesis", id="H-1", fields={"statement": "Method X is inaccurate"})
    assert reply["status"] == "error" and "superseded_by" in reply["message"]


def test_a_claim_made_after_the_outcome_shows(agent):
    agent.register(resource="hypothesis", fields={"id": "H-1", "statement": "h"})
    agent.register(resource="observation", fields={"id": "O-1", "description": "d", "value": 0.5})
    agent.register(resource="prediction", fields={
        "id": "P-1", "observable": "e", "predicted": "between 0.49 and 0.51",
        "hypothesis_ids": ["H-1"], "evidence_kind": "novel_prediction",
    })
    agent.set(resource="observation", id="O-1", fields={"predictions": ["P-1"]})
    assert says(agent.validate()["data"], "after")


@pytest.mark.parametrize("claim", ["<= 5%", "0,03", "0.1-0.2", "~5", "< 0.03 mg/L"])
def test_a_claim_that_cannot_be_read_is_refused_with_a_way_to_write_it(agent, claim):
    agent.register(resource="hypothesis", fields={"id": "H-1", "statement": "h"})
    reply = agent.register(resource="prediction", fields={
        "observable": "e", "predicted": claim, "hypothesis_ids": ["H-1"],
        "evidence_kind": "novel_prediction",
    })
    if reply["status"] == "ok":     # read after all, and then as numbers
        held = agent.get(resource="prediction", id=reply["data"]["id"])["data"]["resource"]
        assert not isinstance(held["predicted"], str)
    else:
        assert '"' in reply["message"] or "'" in reply["message"]


def test_a_dropped_hypothesis_leaves_nothing_that_cannot_be_settled(agent):
    measure(agent, 0.031, 0.01)
    decide(agent, "inconclusive")
    reply = agent.transition(resource="hypothesis", id="H-1", status="retracted")
    assert reply["status"] == "ok"
    assert agent.validate(min_severity="WARNING")["data"].get("findings", []) == []
