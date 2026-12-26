"""The graph must stay consistent whatever order things are changed in."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from episteme.controlplane.check import check_refs
from episteme.epistemic.errors import BrokenReferenceError, DuplicateIdError, InvariantViolation
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.invariants import (
    validate_all,
    validate_retracted_hypothesis_citations,
    validate_untested_assumptions,
)
from episteme.epistemic.model import (
    Acceptance,
    Analysis,
    Assumption,
    AssumptionType,
    Experiment,
    Hypothesis,
    HypothesisStatus,
    Objective,
    ObjectiveKind,
    Observation,
    Prediction,
    PredictionStatus,
)
from episteme.epistemic.types import AssumptionStatus, Criticality, Severity


def test_prediction_keeps_its_observations_through_an_update():
    graph = EpistemicGraph().register_prediction(Prediction("P-1", "yield", 1))
    graph = graph.register_observation(
        Observation("OBS-1", "run", 1, date(2026, 5, 1), predictions={"P-1"})
    )
    graph = graph.update_prediction(Prediction("P-1", "yield", 2))
    assert graph.predictions["P-1"].observations == {"OBS-1"}


def test_registration_ignores_a_supplied_backlink():
    graph = EpistemicGraph().register_prediction(Prediction("P-1", "yield", 1, observations={"GHOST"}))
    assert graph.predictions["P-1"].observations == set()


def test_update_cannot_leave_a_terminal_status():
    graph = EpistemicGraph().register_hypothesis(Hypothesis("H-1", "x"))
    graph = graph.transition_hypothesis("H-1", HypothesisStatus.RETRACTED)
    with pytest.raises(InvariantViolation, match="retracted to active"):
        graph.update_hypothesis(replace(graph.hypotheses["H-1"], status=HypothesisStatus.ACTIVE))


def test_update_can_adjudicate_only_with_evidence():
    graph = EpistemicGraph().register_prediction(Prediction("P-1", "yield", 1))
    confirmed = replace(graph.predictions["P-1"], status=PredictionStatus.CONFIRMED)
    with pytest.raises(InvariantViolation, match="observed value"):
        graph.update_prediction(confirmed)
    graph = graph.update_prediction(replace(confirmed, observed=1))
    assert graph.predictions["P-1"].status == PredictionStatus.CONFIRMED


@pytest.mark.parametrize("status", [PredictionStatus.PENDING, PredictionStatus.NOT_YET_TESTABLE])
def test_supersedes_set_by_an_update_transitions_the_predecessor(status):
    graph = EpistemicGraph().register_prediction(Prediction("P-1", "yield", 1, status=status))
    graph = graph.register_prediction(Prediction("P-2", "yield", 2))
    graph = graph.update_prediction(replace(graph.predictions["P-2"], supersedes="P-1"))
    assert graph.predictions["P-1"].status == PredictionStatus.SUPERSEDED


def test_supersedes_set_by_an_update_must_exist():
    graph = EpistemicGraph().register_prediction(Prediction("P-1", "yield", 1))
    with pytest.raises(BrokenReferenceError):
        graph.update_prediction(replace(graph.predictions["P-1"], supersedes="P-9"))


@pytest.fixture
def linked() -> EpistemicGraph:
    """A graph in which the first entity of each kind is referred to by a second."""
    graph = EpistemicGraph()
    graph = graph.register_objective(Objective("OBJ-1", "new", ObjectiveKind.GOAL))
    graph = graph.register_objective(
        Objective("OBJ-2", "old", ObjectiveKind.GOAL, superseded_by="OBJ-1")
    )
    graph = graph.register_assumption(Assumption("A-1", "x", AssumptionType.EMPIRICAL))
    graph = graph.register_hypothesis(Hypothesis("H-1", "new"))
    graph = graph.register_hypothesis(Hypothesis("H-2", "old", superseded_by="H-1"))
    graph = graph.register_prediction(Prediction("P-1", "yield", 1))
    graph = graph.register_prediction(Prediction("P-2", "yield", 2, supersedes="P-1"))
    graph = graph.register_experiment(
        Experiment("EXP-1", "run", predictions_tested={"P-1"}, assumptions_tested={"A-1"})
    )
    return graph.register_experiment(Experiment("EXP-2", "again", replicate_of="EXP-1"))


@pytest.mark.parametrize("remove, identifier", [
    ("remove_objective", "OBJ-1"), ("remove_assumption", "A-1"), ("remove_hypothesis", "H-1"),
    ("remove_prediction", "P-1"), ("remove_experiment", "EXP-1"),
])
def test_removal_leaves_no_dangling_references(linked, remove, identifier):
    assert check_refs(linked) == []
    assert check_refs(getattr(linked, remove)(identifier)) == []


def test_check_refs_finds_damage_in_a_hand_edited_graph(linked):
    linked.predictions["P-1"].hypothesis_ids.add("H-9")
    linked.assumptions["A-1"].tested_by.add("P-2")
    linked.predictions["P-2"].tests_assumptions.clear()
    messages = [f.message for f in check_refs(linked)]
    assert any("hypothesis_ids references hypothesis 'H-9'" in m for m in messages)
    assert any("tested_by lists 'P-2'" in m for m in messages)


def test_recorded_result_is_independent_of_the_callers_object():
    graph = EpistemicGraph().register_analysis(Analysis("AN-1"))
    result = [1, 2]
    graph = graph.record_analysis_result("AN-1", result)
    result.append(3)
    assert graph.analyses["AN-1"].last_result == [1, 2]


# ── Findings that decide what may be recorded ─────────────────────


def test_an_untested_load_bearing_assumption_warns_and_never_blocks():
    graph = EpistemicGraph().register_assumption(
        Assumption("A-1", "x", AssumptionType.EMPIRICAL, criticality=Criticality.LOAD_BEARING)
    )
    graph = graph.register_hypothesis(Hypothesis("H-1", "x", assumptions={"A-1"}))
    [idle] = validate_untested_assumptions(graph)
    assert idle.severity == Severity.WARNING and "rest on it" not in idle.message

    relying = graph.register_prediction(Prediction("P-1", "y", 1, hypothesis_ids={"H-1"}))
    [used] = validate_untested_assumptions(relying)
    assert used.severity == Severity.WARNING and "active predictions rest on it" in used.message

    testing = graph.register_prediction(
        Prediction("P-1", "y", 1, hypothesis_ids={"H-1"}, tests_assumptions={"A-1"})
    )
    assert validate_untested_assumptions(testing) == []

    done = graph.register_prediction(
        Prediction("P-1", "y", 1, hypothesis_ids={"H-1"}, status=PredictionStatus.REFUTED, observed=2)
    )
    assert [f.severity for f in validate_untested_assumptions(done)] == [Severity.WARNING]

    # Neither taking it out of use nor finding it false makes it tested.
    retired = relying.transition_assumption("A-1", AssumptionStatus.RETIRED)
    assert [f.severity for f in validate_untested_assumptions(retired)] == [Severity.WARNING]
    unused = graph.transition_assumption("A-1", AssumptionStatus.RETIRED)
    assert validate_untested_assumptions(unused) == []
    falsified = relying.transition_assumption("A-1", AssumptionStatus.FALSIFIED)
    assert validate_untested_assumptions(falsified) == []
    assert any(f.severity is Severity.CRITICAL for f in validate_all(falsified))


@pytest.mark.parametrize("fields, severity, said", [
    ({"criticality": Criticality.HIGH, "falsifiable_consequence": "c"}, Severity.WARNING, "HIGH"),
    ({"falsifiable_consequence": "c"}, Severity.WARNING, "falsifiable_consequence"),
    ({}, Severity.INFO, "rest on this"),
])
def test_an_untested_assumption_is_reported_once(fields, severity, said):
    graph = EpistemicGraph().register_assumption(
        Assumption("A-1", "x", AssumptionType.METHODOLOGICAL, **fields))
    graph = graph.register_hypothesis(Hypothesis("H-1", "x", assumptions={"A-1"}))
    assert len(validate_untested_assumptions(graph)) == bool(fields)
    graph = graph.register_prediction(Prediction("P-1", "y", 1, hypothesis_ids={"H-1"}))
    [finding] = [f for f in validate_all(graph) if f.source == "assumptions/A-1"]
    assert finding.severity is severity and said in finding.message
    # Another prediction does not make it a different finding.
    more = graph.register_prediction(Prediction("P-2", "y", 1, hypothesis_ids={"H-1"}))
    assert finding in validate_all(more)


def test_acceptances_have_their_own_copies_and_ids():
    acceptance = Acceptance("AC-1", "hypotheses/H-1", "m", "r")
    graph = EpistemicGraph().register_acceptance(acceptance)
    with pytest.raises(DuplicateIdError):
        graph.register_acceptance(acceptance)
    acceptance.reason = "changed outside"
    assert graph.acceptances["AC-1"].reason == "r"

    updated = graph.update_acceptance(acceptance)
    acceptance.reason = "changed again"
    assert updated.acceptances["AC-1"].reason == "changed outside"
    assert graph.acceptances["AC-1"].reason == "r"

    assert graph.remove_acceptance("AC-1").acceptances == {}
    with pytest.raises(BrokenReferenceError):
        EpistemicGraph().remove_acceptance("AC-1")
    with pytest.raises(BrokenReferenceError):
        EpistemicGraph().update_acceptance(acceptance)


def test_one_finding_per_retracted_citation():
    """So that repairing them one at a time never looks like a new problem."""
    graph = EpistemicGraph()
    for hid in ("H-1", "H-2"):
        graph = graph.register_hypothesis(Hypothesis(hid, "x"))
    graph = graph.register_prediction(Prediction("P-1", "y", 1, hypothesis_ids={"H-1", "H-2"}))
    for hid in ("H-1", "H-2"):
        graph = graph.transition_hypothesis(hid, HypothesisStatus.RETRACTED)
    assert len(validate_retracted_hypothesis_citations(graph)) == 2
