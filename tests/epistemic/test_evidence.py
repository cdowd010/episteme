"""Tests for content-addressed evidence, staleness, and self-attestation."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from episteme.epistemic.errors import BrokenReferenceError
from episteme.epistemic.evidence import evidence_ref, on_trust, stale_parameters
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.invariants import (
    validate_adjudication_rationale,
    validate_stale_analyses,
)
from episteme.epistemic.model import (
    AdjudicationRationale,
    Analysis,
    Assumption,
    Observation,
    Parameter,
    Prediction,
)
from episteme.epistemic.reviews import awaiting_review, decided_alone
from episteme.epistemic.types import (
    AssumptionStatus, AssumptionType, Criticality, ObservationStatus, PredictionStatus, Severity,
)


# ── Staleness ─────────────────────────────────────────────────────


@pytest.fixture
def analysed() -> EpistemicGraph:
    graph = EpistemicGraph().register_parameter(Parameter("PAR-1", "threshold", 0.5))
    graph = graph.register_analysis(Analysis("AN-1", uses_parameters={"PAR-1"}))
    return graph.record_analysis_result("AN-1", 42, result_date=date(2026, 5, 1))


def test_fresh_result_is_not_stale(analysed):
    assert validate_stale_analyses(analysed) == []


@pytest.mark.parametrize("change", [{"value": 0.6}, {"unit": "mV"}, {"uncertainty": 0.1}])
def test_changed_parameter_makes_result_stale_without_any_dates(analysed, change):
    graph = analysed.update_parameter(replace(analysed.parameters["PAR-1"], **change))
    [finding] = validate_stale_analyses(graph)
    assert finding.severity == Severity.WARNING
    assert "PAR-1" in finding.message


def test_changing_only_notes_does_not_make_result_stale(analysed):
    graph = analysed.update_parameter(replace(analysed.parameters["PAR-1"], notes="checked"))
    assert validate_stale_analyses(graph) == []


def test_changing_a_parameter_back_makes_the_result_valid_again(analysed):
    original = analysed.parameters["PAR-1"]
    graph = analysed.update_parameter(replace(original, value=0.6, last_modified=date(2026, 6, 1)))
    assert stale_parameters(graph, graph.analyses["AN-1"]) == {"PAR-1"}
    graph = graph.update_parameter(replace(original, last_modified=date(2026, 6, 2)))
    assert stale_parameters(graph, graph.analyses["AN-1"]) == set()


def test_rerunning_clears_staleness(analysed):
    graph = analysed.update_parameter(replace(analysed.parameters["PAR-1"], value=0.6))
    graph = graph.record_analysis_result("AN-1", 43)
    assert validate_stale_analyses(graph) == []


def test_old_result_entered_after_the_parameter_changed_is_stale():
    """The parameter's present value is not what a backfilled result was computed with."""
    graph = EpistemicGraph().register_parameter(
        Parameter("PAR-1", "threshold", 0.5, last_modified=date(2026, 4, 10))
    )
    graph = graph.register_analysis(Analysis("AN-1", uses_parameters={"PAR-1"}))
    graph = graph.record_analysis_result("AN-1", 42, result_date=date(2026, 4, 5))
    assert stale_parameters(graph, graph.analyses["AN-1"]) == {"PAR-1"}


def test_stale_finding_names_downstream_predictions(analysed):
    graph = analysed.register_prediction(Prediction("P-1", "yield", 1, analyses={"AN-1"}))
    graph = graph.update_parameter(replace(graph.parameters["PAR-1"], value=0.6))
    [finding] = validate_stale_analyses(graph)
    assert "P-1" in finding.message


# ── Pinned evidence ───────────────────────────────────────────────


def _adjudicated(*refs: str, authored_by: str | None = None, recorded_by: str | None = None):
    graph = EpistemicGraph().register_prediction(Prediction("P-1", "yield", 1, observed=1))
    graph = graph.register_observation(Observation(
        "OBS-1", "run", 1, date(2026, 5, 1), predictions={"P-1"}, recorded_by=recorded_by,
    ))
    return graph.update_prediction(replace(
        graph.predictions["P-1"],
        status=PredictionStatus.CONFIRMED,
        adjudication_rationale=AdjudicationRationale("matches", list(refs), authored_by),
    ))


def test_bare_ids_are_pinned_and_external_refs_kept():
    graph = _adjudicated("OBS-1", "doi:10.1000/182")
    refs = graph.predictions["P-1"].adjudication_rationale.evidence_refs
    assert refs == [evidence_ref(graph.observations["OBS-1"]), "doi:10.1000/182"]
    assert refs[0].startswith("OBS-1@sha256:")


def test_unresolvable_evidence_is_rejected():
    with pytest.raises(BrokenReferenceError, match="OBS-9"):
        _adjudicated("OBS-9")


def test_editing_cited_evidence_is_reported():
    graph = _adjudicated("OBS-1")
    assert validate_adjudication_rationale(graph) == []
    graph = graph.update_observation(replace(graph.observations["OBS-1"], value=2))
    [finding] = validate_adjudication_rationale(graph)
    assert "OBS-1 has changed" in finding.message


def test_removing_cited_evidence_is_reported():
    graph = _adjudicated("OBS-1").remove_observation("OBS-1")
    [finding] = validate_adjudication_rationale(graph)
    assert "no longer in the graph" in finding.message


def test_validating_an_observation_does_not_count_as_editing_it():
    graph = _adjudicated("OBS-1").transition_observation("OBS-1", ObservationStatus.VALIDATED)
    assert validate_adjudication_rationale(graph) == []


def test_unrelated_update_does_not_repin_evidence():
    """Re-pinning would hide that the evidence changed after the decision."""
    graph = _adjudicated("OBS-1")
    graph = graph.update_observation(replace(graph.observations["OBS-1"], value=2))
    graph = graph.update_prediction(replace(graph.predictions["P-1"], notes="tidied"))
    assert len(validate_adjudication_rationale(graph)) == 1


# ── Self-attestation ──────────────────────────────────────────────


@pytest.mark.parametrize("author, recorder, waits, alone", [
    ("agent-a", "agent-a", True, True),
    ("agent-b", "agent-a", True, False),
    ("agent-a", None, True, False),
    (None, "agent-a", False, False),        # work done without names is not held up
])
def test_a_verdict_waits_for_someone_other_than_who_decided_it(author, recorder, waits, alone):
    graph = _adjudicated("OBS-1", authored_by=author, recorded_by=recorder)
    prediction = graph.predictions["P-1"]
    assert awaiting_review(graph, prediction) == (author if waits else None)
    assert not waits or decided_alone(graph, prediction) is alone


def test_only_evidence_the_verdict_rests_on_makes_it_independent():
    graph = _adjudicated("OBS-1", authored_by="agent-a", recorded_by="agent-a")
    graph = graph.register_observation(Observation(
        "OBS-2", "replication", 1, date(2026, 5, 2), predictions={"P-1"}, recorded_by="agent-b",
    ))
    assert decided_alone(graph, graph.predictions["P-1"])


# ── What is taken on trust ────────────────────────────────────────


@pytest.mark.parametrize("fields, trusted", [
    ({}, True), ({"status": AssumptionStatus.QUESTIONED}, True),
    ({"tested_by": {"P-1"}}, False), ({"criticality": Criticality.HIGH}, False),
    ({"status": AssumptionStatus.FALSIFIED}, False), ({"status": AssumptionStatus.RETIRED}, False),
])
def test_an_assumption_that_everything_hangs_on_is_taken_on_trust_until_it_is_tested(fields, trusted):
    assert on_trust(Assumption("A-1", "a", AssumptionType.EMPIRICAL, **{
        "criticality": Criticality.LOAD_BEARING, **fields})) is trusted
