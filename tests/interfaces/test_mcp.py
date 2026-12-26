"""The MCP server, called the way an agent calls it."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("mcp.server.mcpserver")

from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

import episteme as ep
from episteme.adapters import JsonRepository
from episteme.client import Workspace
from episteme.epistemic.codec import COLLECTIONS
from episteme.interfaces.mcp.server import build_server

READ_TOOLS = {
    "describe", "get", "list", "search", "query", "evidence", "status", "validate", "history",
}
WRITE_TOOLS = {"register", "record_run", "review", "set", "transition", "remove", "apply"}

PREDICTION = {
    "id": "P-1", "observable": "yield", "predicted": 1.0, "tier": "fully_specified",
    "hypothesis_ids": ["H-1"], "evidence_kind": "novel_prediction",
}


class Agent:
    """Calls tools on a server of its own."""

    def __init__(self, workspace, **options):
        Workspace(workspace).create()
        self.server = build_server(workspace, **options)

    def _run(self, use):
        async def session():
            async with Client(self.server) as client:
                return await use(client)
        return asyncio.run(session())

    def raw(self, tool, **arguments):
        return self._run(lambda client: client.call_tool(tool, arguments))

    def tools(self):
        return {t.name: t for t in self._run(lambda client: client.list_tools()).tools}

    def __getattr__(self, tool):
        def call(**arguments):
            result = self.raw(tool, **arguments)
            reply = result.structured_content
            assert reply, result.content
            assert result.is_error is (reply["status"] not in ("ok", "partial"))
            return reply
        return call


@pytest.fixture
def agent(tmp_path):
    return Agent(tmp_path, agent_id="bot-1")


@pytest.fixture
def ran(agent):
    """An agent that has a hypothesis, a prediction, and an analysis."""
    for resource, fields in (
        ("hypothesis", {"id": "H-1", "statement": "h"}),
        ("prediction", PREDICTION),
        ("analysis", {"id": "AN-1", "path": "fit.py"}),
    ):
        assert agent.register(resource=resource, fields=fields)["status"] == "ok"
    return agent


# ── What is offered ───────────────────────────────────────────────


def test_tools_and_what_they_are_marked_as(agent):
    tools = agent.tools()
    assert set(tools) == READ_TOOLS | WRITE_TOOLS
    for name, tool in tools.items():
        assert tool.annotations.read_only_hint is (name in READ_TOOLS)
        assert tool.description


def test_read_only_server_has_no_way_to_write(tmp_path):
    reviewer = Agent(tmp_path, read_only=True)
    assert set(reviewer.tools()) == READ_TOOLS
    assert reviewer.raw("register", resource="hypothesis", fields={"id": "H-1"}).is_error


@pytest.mark.parametrize("options, offered", [
    ({"read_only": True}, READ_TOOLS), ({"agent_id": "bot-1"}, READ_TOOLS | WRITE_TOOLS),
])
def test_agents_are_told_only_of_tools_they_have_and_in_full(tmp_path, options, offered):
    agent = Agent(tmp_path, **options)
    told = agent.server.instructions
    assert set(re.findall(r"`(\w+)`", told)) & (READ_TOOLS | WRITE_TOOLS) <= offered
    assert len(told) <= 4_096       # Claude Code cuts off what is longer
    for tool in agent.tools().values():
        assert len(tool.description) <= 4_096


@pytest.mark.parametrize("tool, arguments, wrong", [
    ("register", {"resource": "hypothesis", "fields": {"statement": "s"}, "dryrun": True}, "dryrun"),
    ("list", {"resource": "hypothesis", "filter": {"status": "retracted"}}, "filter"),
])
def test_a_misspelled_parameter_is_refused_and_not_ignored(ran, tmp_path, tool, arguments, wrong):
    result = ran.raw(tool, **arguments)
    assert result.is_error
    assert f", not {wrong}. Nothing was done" in result.content[0].text
    assert ep.connect(workspace=tmp_path).list_hypotheses().data[0].id == "H-1"
    assert len(ep.connect(workspace=tmp_path).list_hypotheses().data) == 1
    assert all(
        offered.input_schema["additionalProperties"] is False for offered in ran.tools().values()
    )


def test_a_refusal_is_marked_as_an_error_and_a_partial_save_is_not(ran):
    good = {"verb": "register", "resource": "hypothesis", "fields": {"id": "H-2", "statement": "s"}}
    bad = {"verb": "register", "resource": "hypothesis", "fields": {"id": "H-3"}}
    assert ran.raw("apply", mutations=[bad]).is_error
    partial = ran.raw("apply", mutations=[good, bad])
    assert partial.structured_content["status"] == "partial" and not partial.is_error


def test_reading_writes_nothing(agent, tmp_path):
    def files():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and p.name != ".lock"}

    before = files()
    agent.status()
    agent.validate()
    agent.describe()
    agent.list(resource="hypothesis")
    assert files() == before


@pytest.mark.parametrize("agent_id", [None, ""])
def test_a_server_that_writes_has_to_know_who_for(tmp_path, agent_id):
    with pytest.raises(ValueError, match="agent_id"):
        build_server(tmp_path, agent_id=agent_id)
    done = subprocess.run(
        [sys.executable, "-m", "episteme.interfaces.mcp", "-w", str(tmp_path)],
        capture_output=True, text=True,
    )
    assert done.returncode == 2 and "--agent-id" in done.stderr


# ── Reading ───────────────────────────────────────────────────────


def test_describe_leads_from_overview_to_fields(agent):
    overview = agent.describe()["data"]
    assert "refutation_impact" in overview["queries"]
    for resource in overview["resources"]:
        fields = agent.describe(resource=resource)["data"]["fields"]
        assert "required" not in fields["id"]
        assert overview["resources"][resource]


def test_several_kinds_are_described_at_once(agent):
    both = agent.describe(resource=["hypothesis", "prediction"])["data"]["described"]
    assert [kind["resource"] for kind in both] == ["hypothesis", "prediction"]
    assert "stress_criteria" in both[1]["rarely_needed"]
    [every] = agent.describe(resource=["prediction"], full=True)["data"]["described"]
    assert "stress_criteria" in every["fields"]
    assert agent.describe(resource=["prediction", "nope"])["status"] == "error"


def test_reads(ran):
    assert ran.get(resource="hypothesis", id="H-1")["data"]["resource"]["statement"] == "h"
    assert ran.list(resource="prediction", filters={"status": "pending"})["data"]["count"] == 1
    assert ran.list(resource="prediction", filters={"status": "refuted"})["data"]["count"] == 0
    assert ran.query(name="refutation_impact", id="P-1")["data"]["result"][
        "hypothesis_ids"] == ["H-1"]
    assert ran.evidence(id="H-1")["data"]["own"]["open"] == ["P-1"]
    status = ran.status()
    assert status["message"] == "1 hypothesis; 1 prediction: 1 pending."
    assert [line["id"] for line in status["data"]["awaiting_evidence"]] == ["P-1"]


def test_list_can_be_kept_short(ran):
    listed = ran.list(resource="hypothesis", only=["id", "status"])
    assert listed["data"]["items"] == [{"id": "H-1", "status": "active"}]
    assert "nme" in ran.list(resource="hypothesis", only=["nme"])["message"]
    listed = ran.list(resource="hypothesis", only=["id", "notes", "depends_on"])
    assert listed["data"]["items"] == [{"id": "H-1"}]


def test_history_shows_what_changed(ran):
    ran.set(resource="hypothesis", id="H-1", fields={"statement": "better"})
    latest = ran.history(id="H-1", limit=1)["data"]["items"]
    assert latest[0]["changes"] == {"statement": ["h", "better"]}
    assert latest[0]["who"] == "bot-1"
    assert ran.history(agent_id="nobody")["data"]["count"] == 0
    assert ran.history(id="nope")["status"] == "error"


def test_history_is_short_unless_asked_for_in_full(ran):
    ran.register(resource="hypothesis", fields={
        "id": "H-2", "statement": "word " * 100, "notes": "n" * 500, "scope": "lakes",
    })
    ran.set(resource="hypothesis", id="H-2", fields={"notes": "m" * 500})
    reply = ran.history(id="H-2")
    changed, registered = reply["data"]["items"]
    assert "`full` shows everything" in reply["message"]
    assert set(registered["changes"]) <= {"statement", "status"}
    assert registered["changes"]["statement"][1] == ("word " * 20) + "…"
    assert changed["changes"]["notes"] == ["n" * 100 + "…", "m" * 100 + "…"]
    whole = ran.history(id="H-2", full=True)
    assert "full" not in whole["message"]
    assert whole["data"]["items"][1]["changes"]["scope"] == [None, "lakes"]
    assert whole["data"]["items"][0]["changes"]["notes"][1] == "m" * 500


def test_a_run_takes_the_hash_of_the_file_it_came_from(ran, tmp_path):
    def result(**fields):
        reply = ran.record_run(
            analysis_id="AN-1", result=1.0, description="d", predictions=["P-1"], **fields,
        )
        assert reply["status"] == "ok"
        said = [f["message"] for f in reply.get("findings", [])]
        held = ran.get(resource="analysis", id="AN-1")["data"]["resource"]
        return held.get("last_result_sha"), any("git_sha" in message for message in said)

    assert result() == (None, True)
    (tmp_path / "fit.py").write_text("print(1)")
    first, complains = result()
    assert first.startswith("sha256:") and not complains
    (tmp_path / "fit.py").write_text("print(2)")
    second, _ = result()
    assert second.startswith("sha256:") and second != first
    assert result(git_sha="abc1234")[0] == "abc1234"
    (tmp_path.parent / "outside.py").write_text("x")
    ran.register(resource="analysis", fields={"id": "AN-2", "path": "../outside.py"})
    ran.record_run(analysis_id="AN-2", result=1.0, description="d2", predictions=["P-1"])
    assert "last_result_sha" not in ran.get(resource="analysis", id="AN-2")["data"]["resource"]


def test_a_section_of_status_can_be_listed_whole(ran):
    for number in range(10):
        ran.register(resource="prediction", fields={**PREDICTION, "id": f"P-more-{number}"})
    status = ran.status()["data"]
    assert len(status["awaiting_evidence"]) + status["more_awaiting_evidence"] == 11
    whole = ran.list(resource="prediction", section="awaiting_evidence", limit=8, offset=8)
    assert [item["id"] for item in whole["data"]["items"]] == ["P-more-7", "P-more-8", "P-more-9"]
    assert whole["data"]["count"] == 11
    ran.set(resource="prediction", id="P-1", fields={"status": "not_yet_testable"})
    assert ran.list(resource="prediction", section="awaiting_evidence")["data"]["count"] == 10
    wrong = ran.list(resource="hypothesis", section="awaiting_evidence")
    assert wrong["status"] == "error" and "use one of hypotheses, dropped_or_replaced" in wrong["message"]
    assert ran.status(since="last week")["status"] == "error"


def test_validate_filters_by_severity_but_counts_everything(ran):
    everything = ran.validate()["data"]
    assert everything["info"] and everything["findings"]
    critical = ran.validate(min_severity="CRITICAL")["data"]
    assert critical["findings"] == []
    assert critical["info"] == everything["info"]


@pytest.mark.parametrize("tool, arguments", [
    ("get", {"resource": "hypothesis", "id": "nope"}),
    ("get", {"resource": "nope", "id": "H-1"}),
    ("query", {"name": "nope", "id": "P-1"}),
    ("query", {"name": "refutation_impact", "id": "H-1"}),
    ("evidence", {"id": "nope"}),
    ("describe", {"resource": "nope"}),
    ("list", {"resource": "nope", "only": ["id"]}),
])
def test_mistakes_come_back_as_errors_that_explain(ran, tool, arguments):
    result = getattr(ran, tool)(**arguments)
    assert result["status"] == "error"
    assert result["message"]


# ── Writing ───────────────────────────────────────────────────────


def test_each_write_is_saved_and_attributed(ran, tmp_path):
    ran.set(resource="hypothesis", id="H-1", fields={"notes": "n"})
    assert ep.connect(workspace=tmp_path).get_hypothesis("H-1").data.notes == "n"
    log = (tmp_path / "project" / "data" / "transactions.jsonl").read_text().splitlines()
    assert {json.loads(line)["agent_id"] for line in log} == {"bot-1"}


def test_dry_run_and_errors_save_nothing(ran, tmp_path):
    before = (tmp_path / "project" / "data" / "graph.json").read_bytes()
    assert ran.set(resource="hypothesis", id="H-1", fields={"notes": "n"}, dry_run=True)[
        "status"] == "ok"
    assert ran.set(resource="hypothesis", id="H-1", fields={"note": "n"})["status"] == "error"
    assert ran.transition(resource="hypothesis", id="H-1", status="nope")["status"] == "error"
    assert (tmp_path / "project" / "data" / "graph.json").read_bytes() == before


def test_agents_are_held_to_the_same_invariants(ran):
    retracted = ran.transition(resource="hypothesis", id="H-1", status="retracted")
    assert retracted["status"] == "ok"
    result = ran.register(resource="prediction", fields={**PREDICTION, "id": "P-2"})
    assert result["status"] == "BLOCKED"
    assert result["findings"][0]["severity"] == "CRITICAL"
    assert ran.list(resource="prediction")["data"]["count"] == 1


def test_apply_saves_what_is_sound_unless_told_all_or_none(ran):
    first = {"verb": "register", "resource": "objective",
             "payload": {"id": "OBJ-1", "title": "t", "kind": "goal"}}
    second = {"verb": "remove", "resource": "hypothesis", "identifier": "nope"}
    assert ran.apply(mutations=[first, second], together=True)["status"] == "error"
    assert ran.list(resource="objective")["data"]["count"] == 0
    reply = ran.apply(mutations=[first, second])
    assert reply["status"] == "partial" and reply["changed"] and reply["data"]["ids"] == ["OBJ-1"]
    assert [left["why"] for left in reply["data"]["left_out"]] == ["hypothesis 'nope' not found"]
    assert ran.get(resource="objective", id="OBJ-1")["status"] == "ok"


def test_remove(ran):
    assert ran.remove(resource="hypothesis", id="H-1")["status"] == "error"
    assert ran.remove(resource="prediction", id="P-1")["status"] == "ok"
    assert ran.remove(resource="hypothesis", id="H-1")["status"] == "ok"


# ── Not taking the agent's word for it ────────────────────────────


def test_a_run_is_recorded_together_with_its_observation(ran, tmp_path):
    result = ran.record_run(
        analysis_id="AN-1", result=0.2, observation_id="O-1", description="much lower",
        predictions=["P-1"], observation={"uncertainty": 0.05}, git_sha="abc123",
    )
    assert result["status"] == "ok", result
    client = ep.connect(workspace=tmp_path)
    observation = client.get_observation("O-1").data
    assert (observation.value, observation.uncertainty) == (0.2, 0.05)
    assert observation.status.value == "preliminary"
    assert observation.recorded_by == "bot-1"
    assert observation.predictions == {"P-1"}
    assert client.get_analysis("AN-1").data.last_result == 0.2


def test_a_run_that_measured_several_things_records_each(ran, tmp_path):
    ran.register(resource="prediction", fields={
        "id": "P-2", "observable": "acc", "predicted": "> 0.9", "evidence_kind": "novel_prediction"})
    result = ran.record_run(analysis_id="AN-1", result={"loss": 0.2, "acc": 0.93}, observations=[
        {"description": "loss", "value": 0.2, "uncertainty": 0.05, "predictions": "P-1"},
        {"description": "accuracy", "value": 0.93, "predictions": ["P-2"]},
    ])
    assert result["status"] == "ok", result
    assert result["data"] == {"ids": ["AN-1", "OBS-loss", "OBS-accuracy"]}
    client = ep.connect(workspace=tmp_path)
    assert client.get_prediction("P-1").data.observations == {"OBS-loss"}
    assert client.get_prediction("P-2").data.observations == {"OBS-accuracy"}


@pytest.mark.parametrize("arguments, says", [
    ({}, "give a description, or observations"),
    ({"description": "d", "observations": [{"description": "x", "value": 1}]}, "not both"),
    ({"observations": [{"description": "x"}, {"description": "y", "value": 1}]}, "its own value"),
])
def test_a_run_says_what_it_needs(ran, arguments, says):
    result = ran.record_run(analysis_id="AN-1", result=0.2, **arguments)
    assert result["status"] == "error" and says in result["message"]
    assert "last_result" not in ran.get(resource="analysis", id="AN-1")["data"]["resource"]


def test_a_run_without_a_valid_observation_is_not_recorded(ran):
    result = ran.record_run(
        analysis_id="AN-1", result=0.2, observation_id="O-1", description="d",
        predictions=["P-404"],
    )
    assert result["status"] == "error"
    assert "last_result" not in ran.get(resource="analysis", id="AN-1")["data"]["resource"]


@pytest.mark.parametrize("tool, arguments", [
    ("register", {"resource": "analysis", "fields": {"id": "AN-2", "last_result": 1}}),
    ("set", {"resource": "analysis", "id": "AN-1", "fields": {"last_result": 1}}),
    ("set", {"resource": "analysis", "id": "AN-1", "fields": {"last_result_date": "2026-01-01"}}),
    ("apply", {"mutations": [{"verb": "record_result", "resource": "analysis",
                              "identifier": "AN-1", "payload": {"result": 1}}]}),
    ("apply", {"mutations": [{"verb": "set", "resource": "analysis",
                              "identifier": "AN-1", "payload": {"last_result": 1}}]}),
])
def test_there_is_no_way_to_log_a_result_alone(ran, tool, arguments):
    result = getattr(ran, tool)(**arguments)
    assert result["status"] == "error"
    assert "record_run" in result["message"]


@pytest.mark.parametrize("tool, arguments, phrase", [
    ("set", {"resource": "prediction", "id": "P-1", "fields": {
        "status": "confirmed", "observed": 1.0}}, "evidence_refs"),
    ("set", {"resource": "prediction", "id": "P-1", "fields": {"predicted": 0.2}}, "supersedes"),
    ("remove", {"resource": "observation", "id": "O-1"}, "retracted"),
    ("apply", {"mutations": [{"verb": "remove", "resource": "prediction", "identifier": "P-1"}]},
     "supersedes"),
])
def test_the_rules_for_agents_apply(ran, tool, arguments, phrase):
    """Their details are in tests/controlplane/test_agent_rules.py."""
    ran.record_run(analysis_id="AN-1", result=0.2, observation_id="O-1", description="d",
                   predictions=["P-1"])
    result = getattr(ran, tool)(**arguments)
    assert result["status"] == "error" and phrase in result["message"]


def test_a_run_cannot_be_declared_validated(ran):
    result = ran.record_run(
        analysis_id="AN-1", result=1, observation_id="O-1", description="d",
        observation={"status": "validated"},
    )
    assert result["status"] == "error"


OBSERVATION = {"id": "O-1", "description": "d", "value": 1, "date": "2026-01-01"}


@pytest.mark.parametrize("tool, arguments", [
    ("register", {"resource": "observation", "fields": {**OBSERVATION, "recorded_by": "alice"}}),
    ("set", {"resource": "prediction", "id": "P-1", "fields": {
        "adjudication_rationale": {"text": "t", "authored_by": "alice"}}}),
    ("apply", {"mutations": [{"verb": "register", "resource": "observation",
                              "payload": {**OBSERVATION, "recorded_by": "alice"}}]}),
    ("record_run", {"analysis_id": "AN-1", "result": 1, "observation_id": "O-1",
                    "description": "d", "observation": {"recorded_by": "alice"}}),
])
def test_agents_cannot_write_under_another_name(ran, tool, arguments):
    result = getattr(ran, tool)(**arguments)
    assert result["status"] == "error"
    assert "--agent-id" in result["message"]


def test_a_verdict_awaits_review_until_a_colleague_gives_one(ran, tmp_path):
    ran.record_run(
        analysis_id="AN-1", result=1.0, observation_id="O-1", description="as predicted",
        predictions=["P-1"],
    )
    adjudication = {
        "status": "confirmed", "observed": 1.0,
        "adjudication_rationale": {"text": "within error", "evidence_refs": ["O-1"]},
    }
    own = ran.set(resource="prediction", id="P-1", fields=adjudication)
    assert own["status"] == "ok"
    assert "awaits review by someone else" in own["message"]
    assert "someone else" in ran.review(id="P-1", agrees=True, note="r")["message"]

    reviewer = Agent(tmp_path, agent_id="bot-2")
    reviewed = reviewer.review(id="P-1", agrees=True, note="Recomputed it, and agree")
    assert reviewed["status"] == "ok" and reviewed["data"] == {"id": "R-P-1"}
    assert "awaiting_review" not in reviewer.status()["data"]
    doubt = reviewer.review(id="P-1", agrees=False, note="One run is not enough")
    assert any("bot-2 objects (R-P-1): One run is not enough" == f["message"]
               for f in doubt["findings"])

    first = Agent(tmp_path, agent_id="bot-1")
    refusal = first.transition(resource="review", id="R-P-1", status="withdrawn")
    assert "Only 'bot-2', who gave it" in refusal["message"]
    assert first.get(resource="review", id="R-P-1")["data"]["resource"]["state"] == "open"
    answer = first.set(resource="review", id="R-P-1", fields={"reply": "I ran it again"})
    assert answer["status"] == "ok"
    [listed] = first.list(resource="review")["data"]["items"]
    assert (listed["state"], listed["reply"]) == ("answered", "I ran it again")
    [told] = first.evidence(id="H-1")["data"]["objections"]
    assert (told["about"], told["state"], told["reply"]) == ("P-1", "answered", "I ran it again")
    assert reviewer.transition(resource="review", id="R-P-1", status="withdrawn")["status"] == "ok"


# ── Working side by side ──────────────────────────────────────────


@pytest.fixture
def other(ran, tmp_path):
    """Another agent on the record that ``ran`` works on."""
    return Agent(tmp_path, agent_id="bot-2")


def test_what_someone_else_wrote_is_not_replaced_unseen(ran, other):
    assert other.set(resource="hypothesis", id="H-1", fields={"notes": "Checked by hand"})["status"] == "ok"
    refused = ran.set(resource="hypothesis", id="H-1", fields={"notes": "Mine"})
    assert (refused["status"], refused["changed"]) == ("conflict", False)
    assert refused["data"] == {"now": {"H-1": {"notes": "Checked by hand"}}}
    assert ran.get(resource="hypothesis", id="H-1")["data"]["resource"]["notes"] == "Checked by hand"
    # Having seen it, the agent may mean it.
    assert ran.set(resource="hypothesis", id="H-1", fields={"notes": "Mine"})["status"] == "ok"
    assert ran.set(resource="hypothesis", id="H-1", fields={"notes": "Mine, again"})["status"] == "ok"


def test_making_the_same_change_again_goes_through(ran, other):
    other.set(resource="hypothesis", id="H-1", fields={"notes": "a"})
    change = {"resource": "hypothesis", "id": "H-1", "fields": {"notes": "b"}}
    assert [ran.set(**change)["status"] for _ in range(2)] == ["conflict", "ok"]


def test_a_refusal_shows_the_first_reasons_and_counts_the_rest(ran):
    groups = [f"IG-{number}" for number in range(10)]
    refused = ran.apply(mutations=[
        {"verb": "register", "resource": "independence_group", "payload": {"id": gid, "label": gid}}
        for gid in groups
    ] + [
        {"verb": "register", "resource": "prediction", "payload": {
            **PREDICTION, "id": f"P-{gid}", "independence_group": gid}}
        for gid in groups
    ], together=True)
    assert refused["status"] == "BLOCKED" and len(json.dumps(refused)) < 5_000
    assert len(refused["findings"]) == 10 and refused["more_findings"] >= 35
    assert {finding["severity"] for finding in refused["findings"]} == {"CRITICAL"}


def test_a_dry_run_does_not_count_as_having_written(ran):
    assert ran.get(resource="hypothesis", id="H-1")["status"] == "ok"
    change = {"resource": "hypothesis", "id": "H-1", "fields": {"notes": "mine"}}
    assert ran.set(**change)["changed"]
    tried = ran.set(resource="hypothesis", id="H-1", fields={"notes": "other"}, dry_run=True)
    assert not tried["changed"] and "Dry run" in tried["message"]
    assert ran.set(resource="hypothesis", id="H-1", fields={"notes": "third"})["changed"]


def test_what_was_seen_and_changed_since_is_not_replaced(ran, other):
    other.set(resource="hypothesis", id="H-1", fields={"notes": "a"})
    ran.list(resource="hypothesis", only=["id", "notes"])
    other.set(resource="hypothesis", id="H-1", fields={"notes": "b"})
    assert ran.set(resource="hypothesis", id="H-1", fields={"notes": "c"})["status"] == "conflict"


def test_adding_to_a_list_or_filling_in_a_field_replaces_nothing(ran, other):
    other.set(resource="hypothesis", id="H-1", fields={"tags": ["x"]})
    for fields in ({"tags": ["x", "y"]}, {"notes": "first"}, {"status": "deferred"}):
        assert ran.set(resource="hypothesis", id="H-1", fields=fields)["status"] == "ok"
    assert other.set(resource="hypothesis", id="H-1", fields={"tags": ["x"]})["status"] == "conflict"
    # Moving something out of a status that someone else gave it is no different.
    assert other.transition(resource="hypothesis", id="H-1", status="active")["status"] == "conflict"
    assert other.transition(resource="hypothesis", id="H-1", status="active")["status"] == "ok"


def test_replacing_something_unseen_costs_that_entry_and_not_the_batch(ran, other):
    other.set(resource="hypothesis", id="H-1", fields={"notes": "a"})
    result = ran.apply(mutations=[
        {"verb": "register", "resource": "dead_end", "payload": {
            "id": "DE-1", "title": "t", "description": "d"}},
        {"verb": "set", "resource": "hypothesis", "identifier": "H-1", "payload": {"notes": "b"}},
    ])
    assert result["status"] == "partial"
    assert result["data"]["left_out"][0]["now"] == {"H-1": {"notes": "a"}}
    assert ran.get(resource="dead_end", id="DE-1")["status"] == "ok"
    assert ran.get(resource="hypothesis", id="H-1")["data"]["resource"]["notes"] == "a"


def test_whoever_registers_something_sees_what_says_much_the_same(ran, other):
    first = ran.register(resource="hypothesis", fields={
        "id": "H-runoff", "statement": "Farm runoff lowers the oxygen in the lake"})
    assert "similar" not in first["data"]
    again = other.register(resource="hypothesis", fields={
        "id": "H-oxygen", "statement": "The lake loses oxygen because of runoff from farms"})
    assert again["status"] == "ok" and "similar" in again["message"]
    assert again["data"]["similar"] == [{
        "id": "H-runoff", "text": "Farm runoff lowers the oxygen in the lake", "status": "active"}]
    unrelated = other.register(resource="hypothesis", fields={
        "statement": "Warm water keeps trout from breeding"})
    assert "similar" not in unrelated["data"]


def test_what_a_new_entry_replaces_or_comes_with_is_not_called_similar(ran):
    text = "Farm runoff lowers the oxygen in the lake"
    ran.register(resource="hypothesis", fields={"id": "H-a", "statement": text})
    related = ran.register(resource="hypothesis", fields={
        "id": "H-b", "statement": text + " in summer", "depends_on": ["H-a"]})
    assert "similar" not in related["data"]
    batch = ran.apply(mutations=[
        {"verb": "register", "resource": "assumption",
         "payload": {"id": f"A-{n}", "statement": f"Sensor {n} in the lake is calibrated", "type": "empirical"}}
        for n in (10, 11)
    ])
    assert batch["data"] == {"ids": ["A-10", "A-11"]}


# ── Trouble ───────────────────────────────────────────────────────


def test_an_unreadable_graph_is_reported(agent, tmp_path):
    data = tmp_path / "project" / "data"
    (data / "graph.json").write_text("{")
    result = agent.status()
    assert result["status"] == "error" and "graph.json" in result["message"]


def test_unreadable_settings_are_reported(agent, tmp_path):
    (tmp_path / "episteme.toml").write_text("[episteme")
    result = agent.status()
    assert result["status"] == "error" and "episteme.toml is not valid TOML" in result["message"]


def test_a_conflicting_change_is_reported_as_one(ran, tmp_path, monkeypatch):
    transaction = JsonRepository.transaction

    def overtaken(self, since=None):
        monkeypatch.setattr(JsonRepository, "transaction", transaction)
        with ep.connect(workspace=tmp_path) as other:
            other.set_hypothesis("H-1", notes="theirs")
        return transaction(self, since)

    monkeypatch.setattr(JsonRepository, "transaction", overtaken)
    result = ran.set(resource="hypothesis", id="H-1", fields={"notes": "mine"})
    assert result["status"] == "conflict" and not result["changed"]
    assert ep.connect(workspace=tmp_path).get_hypothesis("H-1").data.notes == "theirs"


# ── Over stdio ────────────────────────────────────────────────────


def test_served_over_stdio(tmp_path):
    Workspace(tmp_path).create()
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "episteme.interfaces.mcp", "-w", str(tmp_path), "--agent-id", "bot-1"],
    )

    async def session():
        async with Client(stdio_client(parameters)) as client:
            return await client.call_tool(
                "register", {"resource": "hypothesis", "fields": {"id": "H-1", "statement": "h"}}
            )

    assert asyncio.run(session()).structured_content["status"] == "ok"
    assert ep.connect(workspace=tmp_path).get_hypothesis("H-1").status == "ok"


# ── Short replies ─────────────────────────────────────────────────


def test_what_is_empty_is_left_out(ran):
    fields = ran.get(resource="prediction", id="P-1")["data"]["resource"]
    assert fields["free_params"] == 0 and "observed" not in fields and "observations" not in fields
    assert set(ran.get(resource="hypothesis", id="H-1")) == {"status", "changed", "message", "data"}
    evidence = ran.evidence(id="H-1")
    assert "inherited" not in evidence["data"] and evidence["message"] == "1 open."


def test_a_write_replies_with_the_ids_concerned(ran):
    assert ran.set(resource="hypothesis", id="H-1", fields={"notes": "n"})["data"] == {"id": "H-1"}
    assert ran.record_run(
        analysis_id="AN-1", result=1, description="Low tide", predictions=["P-1"],
    )["data"] == {"ids": ["AN-1", "OBS-low-tide"]}


def test_long_lists_come_in_parts(agent):
    agent.apply(mutations=[
        {"verb": "register", "resource": "hypothesis", "payload": {"id": f"H-{n}", "statement": f"idea {n}"}}
        for n in range(5)
    ])
    first = agent.list(resource="hypothesis", limit=2)
    assert first["data"]["count"] == 5
    assert first["data"]["items"][0] == {"id": "H-0", "statement": "idea 0", "status": "active"}
    assert "set `offset` to 2" in first["message"]
    last = agent.list(resource="hypothesis", limit=2, offset=4)
    assert [i["id"] for i in last["data"]["items"]] == ["H-4"] and "offset" not in last["message"]
    assert "Showing" not in agent.list(resource="hypothesis")["message"]
    found = agent.search(text="IDEA", limit=3)
    assert found["data"]["count"] == 5 and len(found["data"]["items"]) == 3


def test_what_is_too_long_for_one_reply_is_reached_part_by_part(agent, tmp_path):
    names = [f"H-{number:03}" for number in range(120)]
    with ep.connect(workspace=tmp_path) as client:
        client.apply([
            {"verb": "register", "resource": "hypothesis",
             "payload": {"id": name, "statement": f"{name} matters. " * 60}}
            for name in names
        ])

    def everything(tool, limit=1_000, **arguments):
        found = []
        while True:
            reply = getattr(agent, tool)(**arguments, limit=limit, offset=len(found))
            assert len(json.dumps(reply)) < 50_000      # Claude Code sets aside what is longer
            assert len(reply["data"]["items"]) < 120
            found += reply["data"]["items"]
            if f"set `offset` to {len(found)}" not in reply["message"]:
                assert len(found) == reply["data"]["count"]
                return found

    listed = everything("list", resource="hypothesis")
    assert [item["id"] for item in listed] == names
    assert all(item["statement"] == f"{item['id']} matters. " * 60 for item in listed)
    assert [item["id"] for item in everything("history", full=True)] == names[::-1]
    assert sorted(item["id"] for item in everything("search", text="matters", limit=50)) == names


def test_what_was_left_out_of_a_long_list_does_not_count_as_seen(agent, tmp_path):
    with ep.connect(workspace=tmp_path) as client:
        for name in ("H-1", "H-2"):
            client.register_hypothesis(name, "s", notes=name * 15_000)
    [shown] = agent.list(resource="hypothesis", only=["id", "notes"])["data"]["items"]
    assert shown["id"] == "H-1"
    fields = {"notes": "shorter"}
    assert agent.set(resource="hypothesis", id="H-1", fields=fields)["status"] == "ok"
    assert agent.set(resource="hypothesis", id="H-2", fields=fields)["status"] == "conflict"


def test_findings_can_be_narrowed_down(agent):
    for number in range(4):
        agent.register(resource="assumption", fields={
            "id": f"A-{number}", "statement": "s", "type": "empirical",
        })
    everything = agent.validate()
    assert everything["data"]["warning"] == 4
    [together] = [f for f in everything["data"]["findings"] if f.get("count") == 4]
    assert together["sources"] == [f"assumptions/A-{n}" for n in range(4)]
    assert len(together["codes"]) == 4 and "source" not in together
    agent.register(resource="hypothesis", fields={"statement": "h"})
    shortened = agent.validate(limit=1)
    assert len(shortened["data"]["findings"]) == 1 and "Showing 1 of 2" in shortened["message"]
    [rest] = agent.validate(limit=1, offset=1)["data"]["findings"]
    assert rest not in shortened["data"]["findings"]
    [finding] = agent.validate(id="A-2")["data"]["findings"]
    assert finding["source"] == "assumptions/A-2" and finding["code"]
    assert "findings" in agent.validate(min_severity="CRITICAL")["data"]


# ── IDs and acceptance ────────────────────────────────────────────


def test_agents_registering_at_the_same_time_get_different_ids(tmp_path):
    """Between reading the graph and saving, another agent takes the name."""
    one, other = Agent(tmp_path, agent_id="one"), Agent(tmp_path, agent_id="other")
    transaction, taken = JsonRepository.transaction, []

    def interrupted(*args):
        if len(taken) < 3:
            taken.append(1)
            with pytest.MonkeyPatch.context() as undisturbed:
                undisturbed.setattr(JsonRepository, "transaction", transaction)
                with ep.connect(workspace=tmp_path) as client:
                    client.register("hypothesis", statement="Runoff matters", notes="first")
        return transaction(*args)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(JsonRepository, "transaction", interrupted)
        reply = one.register(resource="hypothesis", fields={"statement": "Runoff matters", "notes": "mine"})
    assert reply["status"] == "ok"
    named = other.get(resource="hypothesis", id=reply["data"]["id"])["data"]["resource"]
    assert named["notes"] == "mine" and named["id"].startswith("H-runoff-matters-")
    assert other.list(resource="hypothesis")["data"]["count"] == 3


def test_a_chosen_id_that_is_taken_is_not_replaced(ran):
    reply = ran.register(resource="hypothesis", fields={"id": "H-1", "statement": "other"})
    assert reply["status"] == "error" and "already exists" in reply["message"]


@pytest.mark.parametrize("tool, arguments", [
    ("register", {"resource": "acceptance", "fields": {
        "source": "hypotheses/H-1", "finding": "f", "reason": "r"}}),
    ("remove", {"resource": "acceptance", "id": "AC-1"}),
    ("set", {"resource": "acceptance", "id": "AC-1", "fields": {"reason": "better"}}),
    ("apply", {"mutations": [{"verb": "remove", "resource": "acceptance", "identifier": "AC-1"}]}),
])
def test_an_agent_cannot_decide_that_a_finding_is_all_right(tmp_path, tool, arguments):
    with ep.connect(workspace=tmp_path) as client:
        client.register_assumption("A-1", "a")
        found = client.validate()[0]
        client.register_acceptance("AC-1", found.source, found.message, "known")
    agent = Agent(tmp_path, agent_id="bot-1")
    reply = getattr(agent, tool)(**arguments)
    assert reply["status"] == "error" and "for a person to decide" in reply["message"]
    assert agent.validate()["data"]["accepted"] == 1
    assert agent.list(resource="acceptance")["data"]["items"][0]["reason"] == "known"


def test_a_folder_without_a_project_is_left_alone(tmp_path):
    agent = Agent.__new__(Agent)
    agent.server = build_server(tmp_path, agent_id="bot-1")
    assert "statement" in agent.describe(resource="hypothesis")["data"]["fields"]
    for reply in (agent.status(), agent.register(resource="hypothesis", fields={"statement": "h"})):
        assert reply["status"] == "error"
        assert reply["message"] == (
            f"There is no Episteme project in {tmp_path.resolve()}. Ask the person you work "
            "with whether to start one there, with: episteme init"
        )
    assert list(tmp_path.iterdir()) == []


def test_the_project_folder_comes_from_claude_code(tmp_path, monkeypatch):
    import sys
    from episteme.interfaces import mcp

    served = {}
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["episteme-mcp", "--agent-id", "claude"])
    monkeypatch.setattr("episteme.interfaces.mcp.server.build_server",
                        lambda workspace, **options: served.update(workspace=workspace) or _Quiet())
    mcp.main()
    assert served["workspace"] == tmp_path


class _Quiet:
    def run(self, transport):
        assert transport == "stdio"


def test_all_that_a_record_holds_can_be_read_in_full(tmp_path):
    stored = Path(__file__).parents[1] / "stored" / "v0.4"
    shutil.copytree(stored, tmp_path, dirs_exist_ok=True)
    long = "All of it matters. " * 3_000
    with ep.connect(workspace=tmp_path) as client:
        [first, *_] = client.list_hypotheses().data
        client.set_hypothesis(first.id, notes=long)
    reader = Agent(tmp_path, agent_id="reader")
    held = json.loads((tmp_path / "project" / "data" / "graph.json").read_text())
    for resource, collection in COLLECTIONS.items():
        for record in held.get(collection, []):
            got = reader.get(resource=resource, id=record["id"])["data"]["resource"]
            given = {name: value for name, value in record.items() if value not in (None, [], {})}
            assert {name: got.get(name) for name in given} == given
    [listed, *_] = reader.list(resource="hypothesis", only=["id", "notes"])["data"]["items"]
    assert listed == {"id": first.id, "notes": long}


def test_a_reviewer_gets_all_it_takes_to_judge_several_verdicts_in_one_call(ran, tmp_path):
    ran.register(resource="observation", fields={
        "id": "OBS-1", "description": "Yield at 20 C", "value": 1.0, "predictions": ["P-1"],
        "methodology": "Weighed twice"})
    ran.set(resource="prediction", id="P-1", fields={
        "status": "confirmed", "adjudication_rationale": {"text": "Equal", "evidence_refs": ["OBS-1"]}})
    colleague = Agent(tmp_path, agent_id="bot-2")

    sheet = colleague.evidence(id="P-1")["data"]
    assert (sheet["status"], sheet["decided_by"], sheet["reason"]) == ("confirmed", "bot-1", "Equal")
    assert (sheet["claim"], sheet["observed"]) == ("1.0", "1.0")
    assert sheet["evidence_kind"] == "novel_prediction" and sheet["hypotheses"] == [["H-1", "h"]]
    [seen] = sheet["evidence"]
    assert seen["methodology"] == "Weighed twice" and seen["recorded_by"] == "bot-1" and seen["cited"]

    both = colleague.evidence(id=["P-1", "H-1"])["data"]["items"]
    assert both[0] == sheet and both[1]["hypothesis_id"] == "H-1"
    refused = colleague.evidence(id=["P-1", "P-9", "nope"])
    assert refused["status"] == "error"
    assert "'P-9'" in refused["message"] and "'nope'" in refused["message"]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("episteme.interfaces.mcp.server._LONGEST", 10)
        cut = colleague.evidence(id=["P-1", "H-1"])
    assert cut["data"]["items"] == [sheet] and "ask for H-1 next" in cut["message"]

    given = colleague.apply(mutations=[{"verb": "review", "id": "P-1", "agrees": True, "note": "Same"}])
    assert given["status"] == "ok"
    assert [made["by"] for made in colleague.evidence(id="P-1")["data"]["reviews"]] == ["bot-2"]


def test_a_long_answer_to_a_query_is_cut_and_says_so(ran, tmp_path):
    with ep.connect(workspace=tmp_path) as client:
        client.register_assumption("A-9", "a", type="empirical")
        for i in range(10, 140):
            client.register_hypothesis(f"H-{i}", "h", assumptions=["A-9"])
    answer = ran.query(name="hypotheses_using_assumption", id="A-9")
    assert len(answer["data"]["result"]) == 100
    assert "shows 100 of 130" in answer["message"]
    whole = ran.query(name="hypotheses_using_assumption", id="A-9", limit=200)
    assert len(whole["data"]["result"]) == 130 and "shows" not in whole["message"]


def test_findings_that_many_entities_share_name_the_first_of_them(ran, tmp_path):
    with ep.connect(workspace=tmp_path) as client:
        for i in range(10, 40):
            client.register_prediction(f"P-{i}", "o", 1)
    [shared] = [f for f in ran.validate()["data"]["findings"] if f.get("count") == 30 and "derivation" in f["message"]]
    assert len(shared["sources"]) == len(shared["codes"]) == 20
