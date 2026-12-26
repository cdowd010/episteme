"""Tests for the evidence summary view."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.model import (
    Analysis,
    AnalysisId,
    Assumption,
    AssumptionId,
    AssumptionType,
    Hypothesis,
    HypothesisId,
    IndependenceGroup,
    PairwiseSeparation,
    HypothesisType,
    Observation,
    ObservationId,
    ObservationStatus,
    Parameter,
    ParameterId,
    Prediction,
    PredictionId,
    PredictionStatus,
    Objective,
    ObjectiveId,
    ObjectiveStatus,
)
from episteme.epistemic.types import (
    AssumptionStatus,
    ConfidenceTier,
    Criticality,
    EvidenceKind,
    HypothesisStatus,
    MeasurementRegime,
)
from episteme.views.evidence import Standing, describe_evidence, evidence_summary
from episteme.views.review import lay_out


def test_evidence_summary_basic(base_graph):
    """Evidence summary for C-001 includes its prediction, assumption, and objective."""
    summary = evidence_summary(base_graph, HypothesisId("C-001"))

    assert summary.hypothesis_id == HypothesisId("C-001")
    assert summary.hypothesis_statement == "Catalyst X increases yield"
    assert summary.hypothesis_status == HypothesisStatus.ACTIVE

    # P-001 is the only prediction depending on C-001
    assert len(summary.predictions) == 1
    pred = summary.predictions[0]
    assert pred.id == PredictionId("P-001")
    assert pred.status == PredictionStatus.PENDING
    assert pred.tier == ConfidenceTier.FULLY_SPECIFIED
    assert pred.predicted == 0.15

    # P-001 has one observation (OBS-002)
    assert len(pred.observations) == 1
    assert pred.observations[0].id == ObservationId("OBS-002")
    assert pred.observations[0].status == ObservationStatus.VALIDATED

    # A-001 is the only assumption for C-001 (direct)
    assert len(summary.assumptions) == 1
    a = summary.assumptions[0]
    assert a.id == AssumptionId("A-001")
    assert a.criticality == Criticality.LOAD_BEARING
    assert a.direct is True

    # T-001 is the motivating objective
    assert len(summary.objectives) == 1
    assert summary.objectives[0].id == ObjectiveId("T-001")
    assert summary.objectives[0].title == "Catalysis Objective"

    assert summary.own == Standing(open=["P-001"])
    assert summary.inherited == Standing()


def test_evidence_summary_missing_hypothesis(base_graph):
    """Requesting a summary for a non-existent hypothesis raises KeyError."""
    with pytest.raises(KeyError):
        evidence_summary(base_graph, HypothesisId("C-MISSING"))


def test_evidence_summary_with_stale_analysis(base_graph):
    """An analysis linked to the hypothesis should be flagged stale when params are outdated."""
    # Link AN-001 to C-001 by updating the hypothesis to include it
    h = base_graph.get_hypothesis(HypothesisId("C-001"))
    updated = Hypothesis(
        id=h.id,
        statement=h.statement,
        type=h.type,
        scope=h.scope,
        refutation_criteria=h.refutation_criteria,
        status=h.status,
        category=h.category,
        assumptions=h.assumptions,
        depends_on=h.depends_on,
        analyses={AnalysisId("AN-001")},
        objectives=h.objectives,
    )
    graph = base_graph.update_hypothesis(updated)

    summary = evidence_summary(graph, HypothesisId("C-001"))

    assert len(summary.analyses) == 1
    assert summary.analyses[0].id == AnalysisId("AN-001")
    assert summary.analyses[0].has_result is True
    assert summary.analyses[0].stale is True


def test_evidence_summary_status_counts():
    """Status counters reflect the predictions correctly."""
    graph = EpistemicGraph()
    graph = graph.register_assumption(
        Assumption(
            id=AssumptionId("A-1"),
            statement="some assumption",
            type=AssumptionType.EMPIRICAL,
            scope="global",
        )
    )
    graph = graph.register_hypothesis(
        Hypothesis(
            id=HypothesisId("H-1"),
            statement="test",
            type=HypothesisType.FOUNDATIONAL,
            scope="global",
            refutation_criteria="show it fails",
            assumptions={AssumptionId("A-1")},
        )
    )
    graph = graph.register_prediction(
        Prediction(
            id=PredictionId("P-1"),
            observable="x",
            tier=ConfidenceTier.FULLY_SPECIFIED,
            status=PredictionStatus.CONFIRMED,
            evidence_kind=EvidenceKind.NOVEL_PREDICTION,
            measurement_regime=MeasurementRegime.MEASURED,
            predicted=1.0,
            hypothesis_ids={HypothesisId("H-1")},
        )
    )
    graph = graph.register_prediction(
        Prediction(
            id=PredictionId("P-2"),
            observable="y",
            tier=ConfidenceTier.CONDITIONAL,
            status=PredictionStatus.REFUTED,
            evidence_kind=EvidenceKind.RETRODICTION,
            measurement_regime=MeasurementRegime.MEASURED,
            predicted=2.0,
            hypothesis_ids={HypothesisId("H-1")},
        )
    )
    graph = graph.register_prediction(
        Prediction(
            id=PredictionId("P-3"),
            observable="z",
            tier=ConfidenceTier.FULLY_SPECIFIED,
            status=PredictionStatus.STRESSED,
            evidence_kind=EvidenceKind.NOVEL_PREDICTION,
            measurement_regime=MeasurementRegime.MEASURED,
            predicted=3.0,
            hypothesis_ids={HypothesisId("H-1")},
        )
    )

    summary = evidence_summary(graph, HypothesisId("H-1"))

    assert summary.own == Standing(confirmed=["P-1"], refuted=["P-2"], stressed=["P-3"])
    assert len(summary.predictions) == 3


def test_evidence_summary_transitive_assumptions():
    """Transitive assumptions are included and marked as indirect."""
    graph = EpistemicGraph()
    graph = graph.register_assumption(
        Assumption(
            id=AssumptionId("A-base"),
            statement="base assumption",
            type=AssumptionType.EMPIRICAL,
            scope="global",
            criticality=Criticality.HIGH,
        )
    )
    graph = graph.register_assumption(
        Assumption(
            id=AssumptionId("A-derived"),
            statement="derived assumption",
            type=AssumptionType.EMPIRICAL,
            scope="global",
            depends_on={AssumptionId("A-base")},
        )
    )
    graph = graph.register_hypothesis(
        Hypothesis(
            id=HypothesisId("H-1"),
            statement="test",
            type=HypothesisType.FOUNDATIONAL,
            scope="global",
            refutation_criteria="show it fails",
            assumptions={AssumptionId("A-derived")},
        )
    )

    summary = evidence_summary(graph, HypothesisId("H-1"))

    assert len(summary.assumptions) == 2
    by_id = {a.id: a for a in summary.assumptions}
    assert by_id[AssumptionId("A-derived")].direct is True
    assert by_id[AssumptionId("A-base")].direct is False
    assert by_id[AssumptionId("A-base")].criticality == Criticality.HIGH


# ── Counting fairly ───────────────────────────────────────────────


def theory(*predictions, separations=(), observations=()):
    """A broad hypothesis, two that depend on it, and three independence groups."""
    graph = EpistemicGraph()
    for hid, depends_on in (("H-0", set()), ("H-1", {"H-0"}), ("H-2", {"H-1"})):
        graph = graph.register_hypothesis(Hypothesis(hid, "h", depends_on=depends_on))
    for gid in ("G-1", "G-2", "G-3"):
        graph = graph.register_independence_group(IndependenceGroup(gid, gid))
    for number, (a, b) in enumerate(separations):
        graph = graph.add_pairwise_separation(PairwiseSeparation(f"S-{number}", a, b, "b"))
    for number, (hypotheses, fields) in enumerate(predictions, start=1):
        graph = graph.register_prediction(Prediction(
            f"P-{number}", "x", 1, hypothesis_ids=hypotheses,
            **{"status": PredictionStatus.CONFIRMED, **fields},
        ))
    for number, linked in enumerate(observations, start=1):
        graph = graph.register_observation(
            Observation(f"O-{number}", "d", 1, date(2026, 1, 1), predictions=linked))
    return graph


FIT = {"tier": ConfidenceTier.CONDITIONAL, "evidence_kind": EvidenceKind.FIT_CONSISTENCY}


def test_own_evidence_is_kept_apart_from_that_of_derived_hypotheses():
    graph = theory(
        ({"H-0"}, {}), ({"H-0", "H-1"}, {}), ({"H-1"}, {}),
        ({"H-2"}, {"status": PredictionStatus.REFUTED}),
    )
    broad = evidence_summary(graph, "H-0")
    assert broad.own == Standing(confirmed=["P-1", "P-2"])
    assert broad.inherited == Standing(confirmed=["P-3"], refuted=["P-4"])
    assert [p.id for p in broad.predictions] == ["P-1", "P-2"]
    assert evidence_summary(graph, "H-2").inherited == Standing()
    assert describe_evidence(broad) == (
        "2 confirmed (nothing says whether they are independent). "
        "Hypotheses that depend on it: 1 confirmed, 1 refuted."
    )


def test_a_hypothesis_does_not_get_credit_for_what_was_derived_from_it():
    summary = evidence_summary(theory(({"H-1"}, {})), "H-0")
    assert summary.own == Standing()
    assert describe_evidence(summary).startswith("No predictions.")


def test_agreement_with_fitted_data_is_not_a_passed_test():
    graph = theory(
        ({"H-0"}, FIT), ({"H-0"}, {}), ({"H-0"}, {**FIT, "status": PredictionStatus.REFUTED}),
        ({"H-0"}, {"tier": ConfidenceTier.FIT_CHECK, "evidence_kind": EvidenceKind.FIT_CONSISTENCY}),
    )
    summary = evidence_summary(graph, "H-0")
    assert summary.own == Standing(confirmed=["P-2"], fitted=["P-1", "P-4"], refuted=["P-3"])
    assert describe_evidence(summary) == "1 confirmed, 1 refuted, 2 fitted to the data."


@pytest.mark.parametrize("groups, separations, observations, lines", [
    (["G-1", "G-1"], [], [], [["P-1", "P-2"]]),
    (["G-1", "G-2"], [("G-1", "G-2")], [], [["P-1"], ["P-2"]]),
    (["G-1", "G-2"], [], [], [["P-1", "P-2"]]),                      # nobody says why
    (["G-1", "G-2"], [("G-2", "G-1")], [{"P-1", "P-2"}], [["P-1", "P-2"]]),    # the same data
    (["G-1", "G-2", None], [("G-1", "G-2")], [], [["P-1"], ["P-2"]]),
    ([None, None], [], [], []),
    # The first two are independent of each other, but the third is not of either.
    (["G-1", "G-2", "G-3"], [("G-1", "G-2")], [], [["P-1", "P-2", "P-3"]]),
    (["G-1", "G-2", "G-3"], [("G-1", "G-2"), ("G-1", "G-3")], [], [["P-1"], ["P-2", "P-3"]]),
])
def test_confirmations_count_separately_only_if_they_are_independent(
    groups, separations, observations, lines
):
    graph = theory(
        *(({"H-0"}, {"independence_group": group}) for group in groups),
        separations=separations, observations=observations,
    )
    assert evidence_summary(graph, "H-0").independent_lines == lines


def test_one_explanation_can_separate_several_groups():
    graph = theory(*(({"H-0"}, {"independence_group": group}) for group in ("G-1", "G-2", "G-3")))
    graph = graph.add_pairwise_separation(
        PairwiseSeparation("S", "G-1", "G-2", "three labs", others={"G-3"}))
    assert evidence_summary(graph, "H-0").independent_lines == [["P-1"], ["P-2"], ["P-3"]]


def test_what_tested_an_earlier_wording_is_told_apart():
    graph = theory(
        ({"H-0"}, {"status": PredictionStatus.REFUTED, "observed": 9}),
        ({"H-0", "H-1"}, {"status": PredictionStatus.PENDING, "observed": None}),
    )
    graph = graph.update_hypothesis(replace(
        graph.hypotheses["H-0"], status=HypothesisStatus.REVISED, superseded_by="H-1"))
    summary = evidence_summary(graph, "H-1")
    assert summary.earlier_wordings == ["H-0"] and summary.earlier.refuted == ["P-1"]
    assert not summary.own.refuted and not summary.earlier.open
    assert "Under earlier wordings (H-0): 1 refuted." in describe_evidence(summary)


@pytest.mark.parametrize("groups, words", [
    (["G-1", "G-1"], "2 confirmed (one line of evidence)."),
    (["G-1", "G-2", None],
     "3 confirmed (2 independent lines of evidence, 1 without an independence group)."),
    (["G-1"], "1 confirmed."),
])
def test_independence_is_put_into_words(groups, words):
    graph = theory(
        *(({"H-0"}, {"independence_group": group}) for group in groups),
        separations=[("G-1", "G-2")],
    )
    assert describe_evidence(evidence_summary(graph, "H-0")) == words


def test_what_it_rests_on_that_no_longer_holds_is_said():
    graph = EpistemicGraph().register_assumption(
        Assumption("A-1", "calibrated", AssumptionType.EMPIRICAL)
    ).register_hypothesis(Hypothesis("H-1", "base")).register_hypothesis(
        Hypothesis("H-2", "built on it", depends_on={"H-1"}, assumptions={"A-1"})
    )
    before = evidence_summary(graph, "H-2")
    assert "Rests on" not in describe_evidence(before) and before.retracted_foundations == []
    graph = graph.transition_assumption("A-1", AssumptionStatus.QUESTIONED)
    graph = graph.transition_hypothesis("H-1", HypothesisStatus.RETRACTED)
    after = evidence_summary(graph, "H-2")
    assert after.retracted_foundations == ["H-1"]
    assert [found.status for found in after.assumptions] == [AssumptionStatus.QUESTIONED]
    assert describe_evidence(after).endswith("Rests on H-1 (retracted), A-1 (questioned).")


def test_a_conclusion_that_hangs_on_an_untested_assumption_says_so():
    graph = EpistemicGraph().register_assumption(Assumption(
        "A-1", "mixed", AssumptionType.EMPIRICAL, criticality=Criticality.LOAD_BEARING))
    graph = graph.register_hypothesis(Hypothesis("H-1", "h", assumptions={"A-1"}))
    graph = graph.register_prediction(Prediction("P-1", "x", 1, hypothesis_ids={"H-1"}))
    assert "Rests on A-1 (load-bearing, and untested)." in describe_evidence(evidence_summary(graph, "H-1"))
    assert lay_out(graph, graph.predictions["P-1"]).on_trust == [("A-1", "mixed")]
    tested = graph.register_prediction(Prediction("P-2", "y", 1, tests_assumptions={"A-1"}))
    assert "Rests on" not in describe_evidence(evidence_summary(tested, "H-1"))
    assert not lay_out(tested, tested.predictions["P-1"]).on_trust
