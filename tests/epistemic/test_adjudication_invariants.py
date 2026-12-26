"""Whether predictions were judged fairly, and what has to follow from it."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from episteme.epistemic.criteria import outcome
from episteme.epistemic.evidence import changed_terms
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.invariants import validate_all
from episteme.epistemic.model import (
    AdjudicationRationale,
    Analysis,
    Assumption,
    Hypothesis,
    Observation,
    Prediction,
)
from episteme.epistemic.types import (
    AssumptionStatus,
    AssumptionType,
    ConfidenceTier,
    EvidenceKind,
    HypothesisStatus,
    MeasurementRegime,
    Fault,
    ObservationStatus,
    PredictionStatus,
    Severity,
)

CONFIRMED, REFUTED = PredictionStatus.CONFIRMED, PredictionStatus.REFUTED
STRESSED, INCONCLUSIVE = PredictionStatus.STRESSED, PredictionStatus.INCONCLUSIVE


def said(graph, about, phrase):
    """Return the messages about one entity that contain a phrase."""
    return [f.message for f in validate_all(graph) if f.source == about and phrase in f.message]


def start(**fields):
    """A hypothesis and a prediction made on 1 January."""
    graph = EpistemicGraph().register_assumption(
        Assumption("A-1", "calibrated", AssumptionType.EMPIRICAL)
    ).register_hypothesis(Hypothesis("H-1", "h", assumptions={"A-1"}))
    return graph.register_prediction(Prediction(**{
        "id": "P-1", "observable": "yield", "predicted": 0.15, "hypothesis_ids": {"H-1"},
        "created": date(2026, 1, 1), **fields,
    }))


def observe(graph, oid="O-1", value=0.15, **fields):
    return graph.register_observation(Observation(**{
        "id": oid, "description": "d", "value": value, "date": date(2026, 2, 1),
        "predictions": {"P-1"}, **fields,
    }))


def revise(graph, **fields):
    return graph.update_prediction(replace(graph.predictions["P-1"], **fields))


def judge(graph, status, cite=(), **fields):
    return revise(
        graph, status=status, **{"observed": 0.15, **fields},
        adjudication_rationale=AdjudicationRationale("because", list(cite)),
    )


# ── The verdict and the numbers ───────────────────────────────────


# 0.02 is far from the predicted 0.15, 0.16 is close to it, and 0.19 is in between.
@pytest.mark.parametrize("status, observed, contradicted", [
    (CONFIRMED, 0.02, True), (CONFIRMED, 0.16, False), (CONFIRMED, 0.19, True),
    (STRESSED, 0.02, True), (STRESSED, 0.16, False), (STRESSED, 0.19, False),
    (INCONCLUSIVE, 0.02, True), (INCONCLUSIVE, 0.16, False), (INCONCLUSIVE, 0.19, False),
    (REFUTED, 0.02, False), (REFUTED, 0.16, True), (REFUTED, 0.19, True),
])
def test_a_verdict_the_numbers_speak_against(status, observed, contradicted):
    graph = judge(
        start(predicted_uncertainty=0.012), status, observed=observed, observed_uncertainty=0.009
    )
    found = said(graph, "predictions/P-1", "combined uncertainties apart")
    assert bool(found) is contradicted
    assert bool(found and "'inconclusive' is for" in found[0]) is (contradicted and observed == 0.19)


@pytest.mark.parametrize("predicted, severity", [
    ("three times as many", Severity.INFO), ("about 3 times as many", Severity.WARNING),
])
def test_a_verdict_that_nothing_could_check_is_pointed_out(predicted, severity):
    graph = judge(start(predicted=predicted), CONFIRMED)
    [finding] = [f for f in validate_all(graph) if "nothing could check" in f.message]
    assert finding.severity == severity
    assert not said(judge(start(predicted=predicted), INCONCLUSIVE), "predictions/P-1", "could check")


@pytest.mark.parametrize("fields", [
    {"observed": 9.0},                                                # no uncertainty at all
    {"observed": "much higher", "observed_uncertainty": 0.1},
    {"observed": {"x": 1}, "observed_uncertainty": {"x": 0.1}},
    {"observed": float("nan"), "observed_uncertainty": 0.1},
    {"observed": True, "observed_uncertainty": 0.1},
    {"observed": 10 ** 400, "observed_uncertainty": 0.1},
])
def test_what_cannot_be_compared_is_not(fields):
    graph = judge(start(), CONFIRMED, **fields)
    assert outcome(graph.predictions["P-1"]) is None
    assert not said(graph, "predictions/P-1", "apart")


@pytest.mark.parametrize("cite", [("O-1",), ("O-1", "O-2")])
def test_each_observation_is_held_against_the_verdict_cited_or_not(cite):
    graph = observe(observe(start(predicted={"below": 1}), "O-1", 0.4), "O-2", 7.0)
    graph = judge(graph, CONFIRMED, cite, observed=0.4)
    against = "O-2 says otherwise: observed 7.0 is outside the predicted < 1"
    assert said(graph, "predictions/P-1", against)
    assert said(judge(graph, REFUTED, cite, observed=7.0), "predictions/P-1", "O-1 says otherwise")
    settled = graph.transition_observation("O-2", ObservationStatus.RETRACTED)
    assert not said(settled, "predictions/P-1", "says otherwise")


def test_evidence_on_both_sides_is_inconclusive():
    graph = observe(start(predicted={"below": 1}), "O-1", 7.0)
    alone = judge(graph, INCONCLUSIVE, ["O-1"], observed=7.0)
    assert said(alone, "predictions/P-1", "outside the predicted < 1")
    both = judge(observe(graph, "O-2", 0.4), INCONCLUSIVE, ["O-1", "O-2"], observed=7.0)
    assert not said(both, "predictions/P-1", "outside the predicted")


def test_a_verdict_on_several_values_at_once_says_which_is_meant():
    graph = observe(start(predicted={"below": 1}), "O-1", {"near": 0.4, "far": {"left": 7, "right": 8}})
    unclear = judge(graph, CONFIRMED, ["O-1"], observed={"near": 0.4})
    assert said(unclear, "predictions/P-1", "cannot be compared with the predicted < 1")
    assert not said(judge(graph, CONFIRMED, ["O-1"], observed=0.4), "predictions/P-1", "observed")
    assert not said(judge(graph, REFUTED, ["O-1"], observed=8), "predictions/P-1", "observed")
    other = judge(graph, CONFIRMED, ["O-1"], observed=0.6)
    assert said(other, "predictions/P-1", "observed is 0.6, but that is no value in the evidence")


@pytest.mark.parametrize("status, observed, contradicted", [
    (CONFIRMED, False, True), (CONFIRMED, True, False),
    (REFUTED, True, True), (REFUTED, False, False),
])
def test_yes_or_no_predictions(status, observed, contradicted):
    graph = judge(start(predicted=True), status, observed=observed)
    found = said(graph, "predictions/P-1", "predicted True and observed")
    assert bool(found) is contradicted


@pytest.mark.parametrize("observed, supported", [
    (0.02, True), (0.025, True), (0.0302, True), (0.035, False), (0.15, False), (0.0, False),
])
def test_the_quoted_value_has_to_come_from_the_observations(observed, supported):
    graph = observe(start(), value=0.02, uncertainty=0.005)
    graph = observe(graph, "O-2", value=0.03, uncertainty=0.005)
    graph = observe(graph, "O-3", value="hard to read")
    graph = revise(graph, observed=observed, observed_uncertainty=0.004)
    assert bool(said(graph, "predictions/P-1", "the evidence says")) is not supported


def test_a_retracted_observation_supports_nothing():
    graph = observe(observe(start(), value=0.15), "O-2", value=0.02)
    graph = graph.transition_observation("O-1", ObservationStatus.RETRACTED)
    graph = revise(graph, observed=0.15)
    assert said(graph, "predictions/P-1", "the evidence says 0.02")


# ── What a refutation leads to ────────────────────────────────────


def test_a_refutation_asks_which_premise_is_wrong_until_one_gives_way():
    graph = judge(observe(start()), REFUTED)
    [message] = said(graph, "predictions/P-1", "still upheld")
    assert "(H-1, A-1)" in message

    revised = graph.transition_hypothesis("H-1", HypothesisStatus.REVISED)
    questioned = graph.transition_assumption("A-1", AssumptionStatus.QUESTIONED)
    for settled in (revised, questioned):
        assert not said(settled, "predictions/P-1", "still upheld")


def test_premises_include_what_the_hypothesis_depends_on():
    graph = EpistemicGraph().register_hypothesis(Hypothesis("H-0", "base"))
    graph = graph.register_hypothesis(Hypothesis("H-1", "h", depends_on={"H-0"}))
    graph = graph.register_prediction(Prediction("P-1", "y", 1, hypothesis_ids={"H-1"}))
    graph = judge(graph, REFUTED)
    assert "(H-0, H-1)" in said(graph, "predictions/P-1", "still upheld")[0]
    graph = graph.transition_hypothesis("H-0", HypothesisStatus.DEFERRED)
    assert not said(graph, "predictions/P-1", "still upheld")


def test_a_failed_test_asks_about_the_assumption_it_tested():
    graph = judge(start(tests_assumptions={"A-1"}), REFUTED)
    assert "P-1" in said(graph, "assumptions/A-1", "still active")[0]
    assert not said(graph, "predictions/P-1", "still upheld")
    graph = graph.transition_assumption("A-1", AssumptionStatus.FALSIFIED)
    assert not said(graph, "assumptions/A-1", "still active")
    assert not said(graph, "predictions/P-1", "still upheld")


def test_a_replacement_does_not_undo_a_refutation():
    graph = judge(start(), REFUTED)
    graph = graph.register_prediction(
        Prediction("P-2", "yield", 0.02, hypothesis_ids={"H-1"}, supersedes="P-1")
    )
    assert graph.predictions["P-1"].status == REFUTED
    assert said(graph, "predictions/P-1", "still upheld")
    assert not said(graph, "predictions/P-1", "not SUPERSEDED")


# ── The terms, once there is evidence ─────────────────────────────


@pytest.mark.parametrize("arrive", [
    observe,
    lambda graph: revise(graph, observed=0.1),
    lambda graph: revise(graph, observed_bound=0.1),
    lambda graph: judge(graph, CONFIRMED),
], ids=["observation", "observed", "bound", "adjudication"])
def test_rewording_shows_from_the_first_evidence_on(arrive):
    graph = revise(start(), predicted=0.14, refutation_criteria="below 0.05")
    assert not said(graph, "predictions/P-1", "Changed after")
    graph = revise(arrive(graph), predicted=0.02, notes="n", derivation="d")
    [message] = said(graph, "predictions/P-1", "Changed after")
    assert "predicted was 0.14, now 0.02" in message
    assert "notes" not in message and "derivation" not in message
    graph = revise(graph, predicted=0.14)
    assert not said(graph, "predictions/P-1", "Changed after")


def test_rewording_together_with_the_evidence_is_no_way_around_it():
    graph = judge(start(), CONFIRMED, predicted=0.02, observed=0.02)
    assert said(graph, "predictions/P-1", "predicted was 0.15, now 0.02")


def test_criteria_added_afterwards_show_as_such():
    graph = revise(observe(start()), refutation_criteria="r" * 100)
    [message] = said(graph, "predictions/P-1", "Changed after")
    assert "refutation_criteria was empty, now 'rrr" in message and len(message) < 150


def test_taking_the_evidence_away_does_not_unfix_the_terms():
    graph = observe(start()).remove_observation("O-1")
    graph = observe(revise(graph, predicted=0.02), "O-2")
    assert said(graph, "predictions/P-1", "predicted was 0.15")


def test_predictions_from_before_terms_were_kept():
    """A graph file from an earlier version has evidence, but no terms."""
    graph = observe(start())
    graph.predictions["P-1"].terms_at_evidence = None
    assert not said(graph, "predictions/P-1", "Changed after")
    assert said(revise(graph, predicted=0.02), "predictions/P-1", "predicted was 0.15")


def test_terms_count_from_registration_if_the_evidence_was_there_already():
    graph = revise(start(observed=0.1), predicted=0.1)
    assert said(graph, "predictions/P-1", "predicted was 0.15")


def test_terms_count_from_a_transition_that_needs_no_value():
    graph = start(measurement_regime=MeasurementRegime.UNMEASURED)
    graph = graph.transition_prediction("P-1", PredictionStatus.STRESSED)
    assert said(revise(graph, predicted=0.1), "predictions/P-1", "predicted was 0.15")


def test_what_the_graph_keeps_track_of_survives_a_replaced_entity():
    graph = observe(observe(start()), "O-2").remove_observation("O-1")
    before = graph.predictions["P-1"], graph.observations["O-2"]
    graph = graph.update_prediction(Prediction("P-1", "yield", 0.15, hypothesis_ids={"H-1"}))
    graph = graph.update_observation(Observation("O-2", "d", 1, date(2026, 2, 1)))
    after = graph.predictions["P-1"], graph.observations["O-2"]
    assert [e.sequence for e in after] == [e.sequence for e in before]
    assert after[0].terms_at_evidence == before[0].terms_at_evidence
    assert after[0].withdrawn_observations == {"O-1", "O-2"}


def test_claiming_less_is_not_held_against_anyone():
    made = {"tier": ConfidenceTier.CONDITIONAL, "evidence_kind": EvidenceKind.RETRODICTION,
            "free_params": 1}
    modest = {"tier": ConfidenceTier.FIT_CHECK, "evidence_kind": EvidenceKind.FIT_CONSISTENCY,
              "free_params": 2}
    bold = {"tier": ConfidenceTier.FULLY_SPECIFIED, "free_params": 0,
            "evidence_kind": EvidenceKind.NOVEL_PREDICTION}
    graph = observe(start(**made))
    assert changed_terms(revise(graph, **modest).predictions["P-1"]) == {}
    assert set(changed_terms(revise(graph, **bold).predictions["P-1"])) == set(bold)


# ── What the hypothesis said ──────────────────────────────────────


def reworded(graph, **fields):
    return graph.update_hypothesis(replace(graph.hypotheses["H-1"], **fields))


def test_a_hypothesis_can_change_until_a_prediction_of_it_is_decided():
    graph = reworded(observe(start()), statement="better", assumptions=set())
    graph = judge(graph, REFUTED)
    assert not said(graph, "hypotheses/H-1", "decided")
    assert "It said 'better'" in said(reworded(graph, statement="best"), "hypotheses/H-1", "Reworded")[0]


@pytest.mark.parametrize("status", [CONFIRMED, STRESSED, INCONCLUSIVE, REFUTED])
def test_a_hypothesis_reworded_after_a_verdict_is_pointed_out(status):
    graph = reworded(judge(observe(start()), status), statement="h, mostly")
    [message] = said(graph, "hypotheses/H-1", "Reworded")
    assert "after P-1 was decided" in message and "'h'" in message
    assert not said(reworded(graph, statement="h"), "hypotheses/H-1", "Reworded")


def test_an_assumption_dropped_after_a_verdict_is_named():
    graph = reworded(judge(observe(start()), CONFIRMED), assumptions=set())
    assert "A-1, which it rested on when P-1 was decided" in \
        said(graph, "hypotheses/H-1", "No longer names")[0]


def test_what_was_tested_first_is_what_counts():
    graph = reworded(judge(observe(start()), CONFIRMED), statement="second")
    graph = graph.register_prediction(Prediction("P-2", "y", 1, hypothesis_ids={"H-1"}))
    graph = graph.update_prediction(replace(
        graph.predictions["P-2"], status=REFUTED, observed=5,
        adjudication_rationale=AdjudicationRationale("because"),
    ))
    graph = judge(graph, REFUTED)
    [message] = said(graph, "hypotheses/H-1", "Reworded")
    assert "after P-1 was decided. It said 'h'" in message


# ── What came first ───────────────────────────────────────────────


def novelty(graph):
    return said(graph, "predictions/P-1", "novel prediction")


def test_dates_tell_whether_a_prediction_was_novel():
    assert not novelty(observe(start()))
    late = observe(start(created=date(2026, 3, 1)))
    assert "O-1" in novelty(late)[0]
    assert not novelty(revise(late, evidence_kind=EvidenceKind.RETRODICTION))
    assert not novelty(late.transition_observation("O-1", ObservationStatus.RETRACTED))


@pytest.mark.parametrize("created", [date(2026, 2, 1), None])
def test_on_the_same_day_the_order_of_registration_tells(created):
    first = observe(start(created=created))
    assert not novelty(first)

    graph = EpistemicGraph().register_hypothesis(Hypothesis("H-1", "h"))
    graph = observe(graph, predictions=set())
    graph = graph.register_prediction(Prediction(
        "P-1", "y", 1, hypothesis_ids={"H-1"}, created=created,
    ))
    graph = graph.update_observation(replace(graph.observations["O-1"], predictions={"P-1"}))
    assert novelty(graph)


# ── All of the evidence ───────────────────────────────────────────


def test_a_decision_has_to_account_for_all_of_the_evidence():
    graph = observe(observe(start()), "O-2", value=0.02)
    graph = judge(graph, CONFIRMED, cite=["O-1"])
    assert "O-2" in said(graph, "predictions/P-1", "does not mention")[0]
    assert not said(judge(graph, CONFIRMED, cite=["O-1", "O-2"]), "predictions/P-1", "not mention")
    retracted = graph.transition_observation("O-2", ObservationStatus.RETRACTED)
    assert not said(retracted, "predictions/P-1", "does not mention")


def test_evidence_that_arrives_after_the_decision_reopens_the_question():
    graph = judge(observe(start()), CONFIRMED, cite=["O-1"])
    assert not said(graph, "predictions/P-1", "does not mention")
    assert said(observe(graph, "O-2"), "predictions/P-1", "does not mention")


def test_taking_an_observation_away_leaves_a_mark():
    graph = observe(observe(start()), "O-2")
    removed = graph.remove_observation("O-1")
    unlinked = graph.update_observation(replace(graph.observations["O-1"], predictions=set()))
    for changed in (removed, unlinked):
        assert "O-1 used to" in said(changed, "predictions/P-1", "taken away")[0]
        assert not said(revise(changed, notes="n"), "predictions/P-1", "O-2 used to")
        assert said(revise(changed, notes="n"), "predictions/P-1", "taken away")

    assert not said(observe(removed, "O-1"), "predictions/P-1", "taken away")
    linked = unlinked.update_observation(graph.observations["O-1"])
    assert not said(linked, "predictions/P-1", "taken away")


def test_a_result_without_its_code_version_is_mentioned():
    graph = EpistemicGraph().register_analysis(Analysis("AN-1", path="fit.py"))
    assert not said(graph, "analyses/AN-1", "git_sha")
    assert said(graph.record_analysis_result("AN-1", 1), "analyses/AN-1", "git_sha")
    assert not said(
        graph.record_analysis_result("AN-1", 1, git_sha="abc"), "analyses/AN-1", "git_sha"
    )


# ── Conclusions that rest on an assumption in doubt ───────────────


def test_a_refuted_test_of_an_assumption_is_reported_until_the_assumption_is_doubted():
    graph = judge(observe(start(conditional_on={"A-1"})), CONFIRMED)
    graph = graph.register_prediction(Prediction(
        id="P-2", observable="scale", predicted=1.0, tests_assumptions={"A-1"},
    ))
    phrase = "a test of it was refuted: P-2"
    assert not said(graph, "predictions/P-1", phrase)
    refuted = graph.update_prediction(replace(
        graph.predictions["P-2"], status=REFUTED, observed=3.0,
    ))
    assert len(said(refuted, "predictions/P-1", phrase)) == 1
    questioned = refuted.transition_assumption("A-1", AssumptionStatus.QUESTIONED)
    assert not said(questioned, "predictions/P-1", phrase)
    assert said(questioned, "predictions/P-1", "questioned assumption A-1")


def test_a_hypothesis_that_was_replaced_is_not_asked_to_be_reconsidered():
    graph = start().transition_assumption("A-1", AssumptionStatus.QUESTIONED)
    assert said(graph, "hypotheses/H-1", "questioned assumption A-1")
    graph = graph.register_hypothesis(Hypothesis("H-2", "narrower"))
    held = graph.hypotheses["H-1"]
    revised = replace(held, status=HypothesisStatus.REVISED)
    assert said(graph.update_hypothesis(revised), "hypotheses/H-1", "questioned assumption A-1")
    replaced = graph.update_hypothesis(replace(revised, superseded_by="H-2"))
    assert not said(replaced, "hypotheses/H-1", "questioned assumption A-1")


# ── Claims worded anew ────────────────────────────────────────────


def reword(graph, old="H-1", new="H-2"):
    graph = graph.register_hypothesis(Hypothesis(new, "narrower"))
    return graph.update_hypothesis(replace(
        graph.hypotheses[old], status=HypothesisStatus.REVISED, superseded_by=new))


def test_a_new_wording_after_a_verdict_has_to_be_tested_itself():
    graph = reword(reword(judge(start(), REFUTED, observed=9)), "H-2", "H-3")
    [message] = said(graph, "hypotheses/H-3", "has not been tested since")
    assert "took the place of H-1, H-2 once P-1 had been decided" in message
    assert not said(graph, "hypotheses/H-2", "has not been tested since")

    def tested(status=CONFIRMED, **fields):
        return graph.register_prediction(Prediction(
            "P-2", "y", 1, hypothesis_ids={"H-3"}, status=status, observed=1, **fields))

    assert not said(tested(), "hypotheses/H-3", "has not been tested since")
    for insufficient in (
        tested(evidence_kind=EvidenceKind.RETRODICTION), tested(PredictionStatus.PENDING),
        tested(INCONCLUSIVE),
    ):
        assert said(insufficient, "hypotheses/H-3", "has not been tested since")


def test_a_new_wording_before_any_verdict_needs_no_test_of_its_own():
    assert not said(reword(start()), "hypotheses/H-2", "has not been tested since")
    undecided = reword(judge(start(), INCONCLUSIVE, observed=0.19))
    assert not said(undecided, "hypotheses/H-2", "has not been tested since")


@pytest.mark.parametrize("fault, severity", [
    (None, Severity.WARNING), (Fault.DERIVATION, Severity.INFO), (Fault.TEST, Severity.INFO),
])
def test_a_refutation_is_answered_by_saying_what_else_was_at_fault(fault, severity):
    graph = revise(start(), status=REFUTED, observed=9, adjudication_rationale=AdjudicationRationale(
        "the estimate left out friction", fault=fault))
    [found] = [f for f in validate_all(graph) if "still upheld" in f.message]
    assert found.severity == severity
    assert ("held to be at fault" in found.message) is (fault is not None)
