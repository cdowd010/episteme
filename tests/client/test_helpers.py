"""The typed helpers must cover the whole model, and stay that way."""
from __future__ import annotations

from dataclasses import fields
from datetime import date
import inspect

import pytest

import episteme as ep
from episteme.client._client import EpistemeClient
from episteme.epistemic.codec import ENTITY_TYPES, managed_fields, status_enum_type
from episteme.epistemic.graph import EpistemicGraph

PLURALS = {"hypothesis": "hypotheses", "analysis": "analyses", "discovery": "discoveries"}


@pytest.fixture
def client():
    return ep.connect(graph=EpistemicGraph(), raise_on_error=True)


@pytest.mark.parametrize("resource", ENTITY_TYPES)
def test_register_helper_offers_every_field(resource):
    if resource == "review":
        pytest.skip("given with `review`")
    offered = set(inspect.signature(getattr(EpistemeClient, f"register_{resource}")).parameters)
    writable = {f.name for f in fields(ENTITY_TYPES[resource])} - set(managed_fields(resource))
    assert offered - {"self", "dry_run"} == writable


@pytest.mark.parametrize("resource", ENTITY_TYPES)
def test_every_resource_has_every_helper(resource):
    for name in ("get_{0}", "set_{0}", "remove_{0}", "list_{1}"):
        assert hasattr(EpistemeClient, name.format(resource, PLURALS.get(resource, f"{resource}s")))
    assert hasattr(EpistemeClient, f"transition_{resource}") is (status_enum_type(resource) is not None)


def test_fields_reach_the_entity(client):
    """Several of these used to be missing from the helpers, or dropped."""
    client.register_analysis("AN-1")
    client.register_experiment("EXP-1", "run")
    client.register_prediction(
        "P-1", "yield", 0.15, analyses=("AN-1",), predicted_uncertainty=0.01, tags={"t"},
        created=date(2026, 5, 1), adjudication_rationale={"text": "why"},
    )
    client.register_observation(
        "OBS-1", "d", 0.14, "2026-05-01", uncertainty=0.01, systematic_uncertainty=0.002,
        methodology="GC", experiment="EXP-1", predictions=(p for p in ["P-1"]), recorded_by="lab",
    )
    prediction = client.get_prediction("P-1").data
    assert (prediction.analyses, prediction.predicted_uncertainty) == ({"AN-1"}, 0.01)
    assert (prediction.tags, prediction.created) == ({"t"}, date(2026, 5, 1))
    assert prediction.adjudication_rationale.text == "why"
    observation = client.get_observation("OBS-1").data
    assert (observation.uncertainty, observation.experiment, observation.recorded_by) == (0.01, "EXP-1", "lab")


def test_a_lone_id_is_read_as_a_list_of_one():
    client = ep.connect(graph=EpistemicGraph(), raise_on_error=True)
    client.register_assumption("A-1", "holds")
    assert client.register_hypothesis("H-1", "x", assumptions="A-1").data.assumptions == {"A-1"}
    client.register_prediction("P-1", "y", 1, hypothesis_ids="H-1")
    client.register_observation("O-1", "y", 1, predictions="P-1")
    decided = client.set_prediction("P-1", status="confirmed", observed=1, adjudication_rationale={
        "text": "as predicted", "evidence_refs": "O-1",
    })
    [ref] = decided.data.adjudication_rationale.evidence_refs
    assert ref.startswith("O-1@sha256:")
    assert client.set_hypothesis("H-1", tags="core").data.tags == {"core"}


def test_status_defaults(client):
    assert client.register_objective("OBJ-1", "t", "goal").data.status.value == "active"
    assert client.register_discovery("D-1", "t", "2026-05-01", "s", "i").data.status.value == "new"
    assert client.register_dead_end("DE-1", "t", "d").data.status.value == "active"


def test_record_run_returns_typed_entities(client):
    client.register_parameter("PAR-1", "n", 1)
    client.register_analysis("AN-1", uses_parameters=["PAR-1"])
    analysis, observation = client.record_run(
        "AN-1", 0.14, observation_id="OBS-1", description="fit", uncertainty=0.01, git_sha="abc"
    ).data
    assert (analysis.last_result, observation.value, observation.uncertainty) == (0.14, 0.14, 0.01)
    assert not client.validate()
    client.set_parameter("PAR-1", value=2)
    assert any("stale" in f.message for f in client.validate())


def test_a_run_can_record_several_observations(client):
    client.register_analysis("AN-1")
    client.register_prediction("P-1", "loss", "< 0.3")
    analysis, loss, accuracy = client.record_run("AN-1", [0.2, 0.93], git_sha="abc", observations=[
        {"id": "OBS-1", "description": "loss", "value": 0.2, "predictions": ["P-1"]},
        {"description": "accuracy", "value": 0.93},
    ]).data
    assert analysis.last_result == [0.2, 0.93]
    assert (loss.id, loss.value, loss.predictions, accuracy.value) == ("OBS-1", 0.2, {"P-1"}, 0.93)
    assert loss.date == accuracy.date == analysis.last_result_date
    assert loss.source == accuracy.source == "analysis:AN-1@abc"
    with pytest.raises(TypeError, match="not both"):
        client.record_run("AN-1", 1, description="d", observations=[{"description": "x"}])
    with pytest.raises(TypeError, match="give a description"):
        client.record_run("AN-1", 1)


def test_dates_are_today_unless_given(client):
    assert client.register_observation("OBS-1", "d", 1).data.date == date.today()
    assert client.register_discovery("D-1", "t", None, "s", "i").data.date == date.today()
    assert client.register_observation("OBS-2", "d", 1, "2026-05-01").data.date == date(2026, 5, 1)
    described = client.gateway.describe("observation").data["fields"]["date"]
    assert described["default"] == "today" and "required" not in described


def test_record_analysis_result(client):
    client.register_analysis("AN-1")
    result = client.record_analysis_result("AN-1", {"slope": 1.2}, git_sha="abc", result_date="2026-05-01")
    assert result.data.last_result == {"slope": 1.2}
    assert result.data.last_result_date == date(2026, 5, 1)


def test_apply_takes_mutations(client):
    result = client.apply([
        ep.Mutation("register", "assumption", payload={"id": "A-1", "statement": "s", "type": "empirical"}),
        ep.Mutation("register", "hypothesis", payload={"id": "H-1", "statement": "x", "assumptions": ["A-1"]}),
    ])
    assert [entity.id for entity in result.data] == ["A-1", "H-1"]
    assert client.get_assumption("A-1").data.used_in_hypotheses == {"H-1"}


def test_assumption_lifecycle(client):
    client.register_assumption("A-1", "s")
    assert client.transition_assumption("A-1", "questioned").data.status.value == "questioned"


def test_a_failed_operation_raises_unless_asked_not_to():
    with pytest.raises(ep.EpistemeClientError) as caught:
        ep.connect(graph=EpistemicGraph()).get_hypothesis("H-9")
    assert caught.value.status == "error"
    lenient = ep.connect(graph=EpistemicGraph(), raise_on_error=False)
    assert lenient.get_hypothesis("H-9").status == "error"
    with pytest.raises(ep.EpistemeClientError):
        ep.EpistemeClient(lenient.gateway).get_hypothesis("H-9")


def test_an_id_is_assigned_if_none_is_given(client):
    assert client.register_hypothesis(None, "Runoff matters").data.id == "H-runoff-matters"
    assert client.register("hypothesis", statement="Algae grow").data.id == "H-algae-grow"
    client.register_analysis("AN-1")
    _, observation = client.record_run("AN-1", 1, description="Oxygen at noon").data
    assert observation.id == "OBS-oxygen-noon"
