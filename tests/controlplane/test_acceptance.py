"""Accepting findings that are all right as they are."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.controlplane.merge import merge_states
from episteme.controlplane.validate import mark_accepted, validate_project
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.history import build_graph, graph_state
from episteme.epistemic.types import Finding, Severity
from episteme.views.health import summarize_findings


@pytest.fixture
def client():
    client = ep.connect(graph=EpistemicGraph(), agent_id="ada")
    client.register_assumption("A-1", "a", type="empirical")
    return client


def test_an_accepted_finding_is_not_open(client):
    [finding] = client.validate()
    acceptance = client.accept(finding, "nothing could show it").data
    assert (acceptance.source, acceptance.finding) == (finding.source, finding.message)
    assert acceptance.accepted_by == "ada" and acceptance.created
    assert client.validate() == []
    [marked] = client.validate(include_accepted=True)
    assert marked.accepted == "nothing could show it" and marked.code == finding.code
    report = summarize_findings([marked])
    assert (report.overall, report.findings, report.accepted_count) == ("HEALTHY", [], 1)
    client.remove_acceptance(acceptance.id)
    assert client.validate() == [finding]


def test_it_is_open_again_when_the_facts_change(client):
    client.register_prediction("P-1", "y", 1, predicted_uncertainty=0.1)
    client.register_observation("O-1", "d", 2, "2026-01-01", predictions=["P-1"])
    client.set_prediction("P-1", status="confirmed", observed=2, observed_uncertainty=0.1)
    apart = lambda: [f for f in client.validate() if "uncertainties apart" in f.message]
    client.accept(apart()[0], "outlier, see notes")
    assert apart() == []
    client.set_prediction("P-1", observed=3)
    assert len(apart()) == 1


@pytest.mark.parametrize("reason", ["", "  "])
def test_a_reason_is_required(client, reason):
    with pytest.raises(ep.EpistemeClientError, match="reason"):
        client.accept(client.validate()[0], reason)


def test_only_what_is_there_can_be_accepted(client):
    with pytest.raises(ep.EpistemeClientError, match="no finding 'abc'"):
        client.accept("abc", "r")
    finding = client.validate()[0]
    client.accept(finding, "r")
    with pytest.raises(ep.EpistemeClientError, match="already"):
        client.accept(finding, "r")


def test_a_critical_finding_stays_open_whatever_is_recorded(client):
    client.register_hypothesis("H-1", "h", assumptions=["A-1"])
    client.transition_assumption("A-1", "falsified")
    critical = next(f for f in client.validate() if f.severity is Severity.CRITICAL)
    with pytest.raises(ep.EpistemeClientError, match="resolved, not accepted"):
        client.accept(critical, "r")
    client.register_acceptance(None, critical.source, critical.message, "r")
    assert critical in client.validate()


def test_acceptances_are_matched_by_entity_and_wording():
    graph = ep.connect(graph=EpistemicGraph())
    graph.register_acceptance("AC-1", "hypotheses/H-1", "m", "r")
    findings = [Finding(Severity.INFO, *about) for about in (
        ("hypotheses/H-1", "m"), ("hypotheses/H-2", "m"), ("hypotheses/H-1", "n"))]
    marked = mark_accepted(graph.gateway.graph, findings)
    assert [f.accepted for f in marked] == ["r", None, None]
    assert len({f.code for f in findings}) == 3


def test_an_acceptance_goes_with_its_entity(tmp_path):
    """The next entity to get the ID may be about something else."""
    with ep.connect(workspace=tmp_path) as client:
        for number in (1, 2):
            client.register_assumption(None, f"a{number}", type="empirical")
        for finding in client.validate():
            client.accept(finding, "r")
    with ep.connect(workspace=tmp_path) as client:
        client.remove_assumption("A-002")
        assert [a.source for a in client.list_acceptances().data] == ["assumptions/A-001"]
    with ep.connect(workspace=tmp_path) as client:
        assert client.register_assumption(None, "another", type="empirical").data.id == "A-002"
        assert [f.source for f in client.validate()] == ["assumptions/A-002"]


def test_an_acceptance_left_behind_does_not_count_for_a_new_entity(client):
    """One is left when someone accepts a finding while another removes the entity."""
    [finding] = client.validate()
    client.remove_assumption("A-1")
    client.register_acceptance(None, finding.source, finding.message, "r")
    client.register_assumption("A-1", "another", type="empirical")
    assert client.validate() == [finding]


def test_an_acceptance_follows_an_entity_that_a_merge_renames():
    """It must not come to cover the other side's entity of the same ID."""
    sides = []
    for who in ("ours", "theirs"):
        side = ep.connect(graph=EpistemicGraph())
        side.register_assumption("A-1", who, type="empirical")
        side.register_parameter("PAR-1", who, 1)
        side.register_acceptance(None, "parameters/A-1", who, "about something else")
        if who == "theirs":
            side.accept(side.validate()[0], "r")
        sides.append(graph_state(side.gateway.graph))
    merged = build_graph(merge_states({}, *sides).state)
    assert {f.source: f.accepted for f in validate_project(merged)} == {
        "assumptions/A-1": None, "assumptions/A-1-2": "r"}
    assert "parameters/A-1-2" not in {a.source for a in merged.acceptances.values()}
