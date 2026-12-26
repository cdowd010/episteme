"""A second opinion on a verdict: who may give one, and what it settles."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.controlplane.gateway import Mutation
from episteme.epistemic.codec import content_hash, entity_to_dict
from episteme.epistemic.evidence import prediction_terms
from episteme.epistemic.model import EarlierReview
from episteme.epistemic.overview import overview_of
from episteme.epistemic.reviews import awaiting_review, counts, state_of, verdict_hash
from episteme.epistemic.types import PredictionStatus
from episteme.views.evidence import describe_evidence, evidence_summary
from episteme.views.review import format_verdict, lay_out, review_queue

DAY = "2026-12-01"


def connect(workspace, name=None, **options):
    return ep.connect(workspace=workspace, agent_id=name, raise_on_error=False, **options)


@pytest.fixture
def decided(tmp_path):
    """P-1 confirmed by 'ana', who also ran the analysis that bears on it."""
    with connect(tmp_path, "ana") as ana:
        ana.register_hypothesis("H-1", "Label smoothing improves calibration")
        ana.register_prediction("P-1", "ECE", "< 0.03", hypothesis_ids=["H-1"])
        ana.register_analysis("AN-1", path="train.py")
        ana.record_run("AN-1", 0.021, observation_id="O-1", description="ECE over 3 seeds",
                       uncertainty=0.002, predictions=["P-1"], git_sha="abc1234")
        result = ana.set_prediction(
            "P-1", status="confirmed", observed=0.021, observed_uncertainty=0.002,
            adjudication_rationale={"text": "Below 0.03 on every seed", "evidence_refs": ["O-1"]},
        )
        assert result.status == "ok", result.message
    return tmp_path


def waiting(client):
    """The verdicts that await review, first those by whoever recorded all of the evidence."""
    return [(note.about, note.rank) for note in overview_of(client.gateway.graph).first("awaiting_review")]


def objects(client):
    return [f.message for f in client.validate() if "objects" in f.message]


def prediction(client):
    return client.get_prediction("P-1").data


def reviews(client):
    return client.list_reviews().data


# ── When a verdict waits ──────────────────────────────────────────


def test_a_verdict_decided_alone_waits_for_someone_else(decided):
    client = connect(decided)
    assert waiting(client) == [("P-1", 0)]
    assert awaiting_review(client.gateway.graph, prediction(client)) == "ana"


def test_a_verdict_on_evidence_by_others_waits_too_but_less_urgently(decided):
    with connect(decided, "ben") as ben:
        ben.register_observation("O-2", "ECE, rerun", 0.022, DAY, predictions=["P-1"])
        assert waiting(ben) == [("P-1", 0)]         # the verdict does not rest on it
    with connect(decided, "ana") as ana:
        ana.set_prediction("P-1", adjudication_rationale={"text": "t", "evidence_refs": ["O-1", "O-2"]})
        assert waiting(ana) == [("P-1", 1)]


def test_a_verdict_that_leaves_the_question_open_needs_no_review(decided):
    with connect(decided, "ana") as ana:
        ana.set_prediction("P-1", status="inconclusive", adjudication_rationale={
            "text": "one seed failed", "evidence_refs": ["O-1"]})
        assert not waiting(ana)


def test_work_done_without_names_is_not_held_up(tmp_path):
    with connect(tmp_path) as client:
        client.register_prediction("P-1", "ECE", "< 0.03")
        client.register_observation("O-1", "ECE", 0.02, DAY, predictions=["P-1"])
        client.set_prediction("P-1", status="confirmed", observed=0.02, adjudication_rationale={
            "text": "below", "evidence_refs": ["O-1"],
        })
        assert awaiting_review(client.gateway.graph, prediction(client)) is None
        assert review_queue(client.gateway.graph) == []
        assert [v.id for v in review_queue(client.gateway.graph, everything=True)] == ["P-1"]


# ── Who may review, and how ───────────────────────────────────────


def test_a_colleague_who_agrees_settles_it(decided):
    with connect(decided, "ben") as ben:
        result = ben.review("P-1", agree=True)
        assert result.status == "ok", result.message
        assert result.message == "Agreed with the verdict on 'P-1' (confirmed)"
        review = result.data
        assert (review.id, review.prediction) == ("R-P-1", "P-1")
        assert (review.by, review.agrees, review.note) == ("ben", True, None)
        assert (review.verdict, review.verdict_status) == (verdict_hash(prediction(ben)), "confirmed")
        assert not waiting(ben)


def test_every_review_is_kept(decided):
    with connect(decided, "ben") as ben:
        ben.review("P-1", agree=False, note="One seed is an outlier")
    with connect(decided, "cy") as cy:
        cy.review("P-1", agree=True, note="So what")
        assert {(r.by, r.agrees) for r in reviews(cy)} == {("ben", False), ("cy", True)}
        assert objects(cy) == ["ben objects (R-P-1): One seed is an outlier"]


def test_a_reviewer_who_changes_their_mind_gives_another_review(decided):
    with connect(decided, "ben") as ben:
        first = ben.review("P-1", agree=False, note="One seed is an outlier").data
        second = ben.review("P-1", agree=True, note="It is not").data
        assert first.id == second.id
        [review] = reviews(ben)
        assert (review.agrees, review.note) == (True, "It is not")
        assert not objects(ben)


# ── Objections ────────────────────────────────────────────────────


@pytest.fixture
def disputed(decided):
    """'ben' objects to the verdict on P-1."""
    with connect(decided, "ben") as ben:
        assert ben.review("P-1", agree=False, note="One seed is an outlier").status == "ok"
    return decided


def test_an_objection_outlives_another_wording_of_the_reason(disputed):
    client = connect(disputed)
    assert objects(client) == ["ben objects (R-P-1): One seed is an outlier"]
    assert not waiting(client)
    with connect(disputed, "ana") as ana:
        ana.set_prediction("P-1", adjudication_rationale={
            "text": "Below 0.03 on every seed, the outlier included", "evidence_refs": ["O-1"],
        })
        assert objects(ana)
        ana.set_prediction("P-1", observed_uncertainty=0.0021)
        assert objects(ana)         # it is still the verdict that ben objects to
        assert [n.about for n in overview_of(ana.gateway.graph).first("open_objections")] == ["R-P-1"]


def test_an_objection_is_settled_by_another_verdict(disputed):
    with connect(disputed, "ana") as ana:
        ana.set_prediction("P-1", status="inconclusive", adjudication_rationale={
            "text": "ben is right", "evidence_refs": ["O-1"]})
        assert not objects(ana)
        ana.set_prediction("P-1", status="confirmed", adjudication_rationale={
            "text": "or not", "evidence_refs": ["O-1"]})
        assert objects(ana)


def test_an_objection_is_settled_by_whoever_raised_it(disputed):
    with connect(disputed, "ben") as ben:
        assert ben.withdraw_review("R-P-1").status == "ok"
        assert not objects(ben)
        assert waiting(ben)
        ben.review("P-1", agree=False, note="On second thought")
        assert {(r.id == "R-P-1", r.status.value) for r in reviews(ben)} == \
            {(True, "withdrawn"), (False, "standing")}


def test_an_agent_can_answer_an_objection_but_not_close_it(disputed):
    with connect(disputed, "ana", agent_rules=True) as ana:
        for result in (
            ana.withdraw_review("R-P-1"),
            ana.set("review", "R-P-1", note="Never mind"),
        ):
            assert result.status == "error" and "Only 'ben', who gave it" in result.message
        assert "stays on record" in ana.remove("review", "R-P-1").message
        assert ana.reply_to_review("R-P-1", "It has the same seed count").status == "ok"
        assert objects(ana) == [
            "ben objects (R-P-1): One seed is an outlier. ana replied: It has the same seed count"]
    with connect(disputed, "cy", agent_rules=True) as cy:
        assert "ana replied to R-P-1 already" in cy.reply_to_review("R-P-1", "No").message
    with connect(disputed, "ben", agent_rules=True) as ben:
        assert "for whoever your review concerns" in ben.reply_to_review("R-P-1", "Hm").message
        assert ben.set("review", "R-P-1", note="Two seeds are outliers").status == "ok"
        assert ben.withdraw_review("R-P-1").status == "ok"


def test_a_person_can_settle_an_objection(disputed):
    with connect(disputed, "ana") as ana:
        assert ana.withdraw_review("R-P-1").status == "ok"
        assert not objects(ana)


@pytest.mark.parametrize("resource, over", [
    ("hypothesis", "retracted"), ("assumption", "falsified"), ("discovery", "archived"),
])
def test_what_is_no_verdict_can_be_objected_to(decided, resource, over):
    identifier = {"hypothesis": "H-1", "assumption": "A-1", "discovery": "D-1"}[resource]
    with connect(decided, "ana") as ana:
        ana.register_assumption("A-1", "The seeds are representative", type="empirical")
        ana.register_discovery("D-1", "Smoothing helps", DAY, summary="s", impact="i")
    with connect(decided, "ben") as ben:
        assert "can only be objected to" in ben.review(identifier, agree=True, note="n").message
        result = ben.review(identifier, agree=False, note="Not shown")
        assert result.message == f"Objected to {identifier!r}"
        assert getattr(result.data, resource) == identifier and result.data.verdict is None
        assert objects(ben) == [f"ben objects (R-{identifier}): Not shown"]
    with connect(decided, "ana", agent_rules=True) as ana:
        # Taking away what is objected to would take the objection away too.
        refusal = ana.remove(resource, identifier).message
        assert "still referenced" in refusal if resource == "hypothesis" else "stays on record" in refusal
        ana.transition(resource, identifier, over)
        assert not objects(ana)


def test_what_is_removed_takes_its_reviews_along(decided):
    with connect(decided, "ana") as ana:
        ana.register_hypothesis("H-2", "h")
    with connect(decided, "ben") as ben:
        ben.review("H-2", agree=False, note="n")
        ben.remove("hypothesis", "H-2")
        assert reviews(ben) == []


# ── Who may not ───────────────────────────────────────────────────


@pytest.mark.parametrize("name, agree, note, says", [
    (None, True, "fine", "needs the name of whoever gives it"),
    ("ana", True, "fine", "'ana' decided P-1 or recorded evidence it rests on"),
    ("ben", False, None, "Say why you disagree"),
    ("ben", False, "   ", "Say why you disagree"),
])
def test_a_review_is_refused(decided, name, agree, note, says):
    client = connect(decided, name)
    result = client.review("P-1", agree=agree, note=note)
    assert result.status == "error" and says in result.message
    assert reviews(client) == []


def test_evidence_recorded_by_the_reviewer_rules_them_out(decided):
    with connect(decided, "ben") as ben:
        ben.register_observation("O-2", "ECE, rerun", 0.022, DAY, predictions=["P-1"])
    with connect(decided, "ana") as ana:
        ana.set_prediction("P-1", adjudication_rationale={"text": "t", "evidence_refs": ["O-1", "O-2"]})
    assert "evidence it rests on" in connect(decided, "ben").review("P-1", agree=True).message


def test_there_has_to_be_something_to_review(decided):
    with connect(decided, "ana") as ana:
        ana.register_prediction("P-2", "ECE", "< 0.05")
        ana.register_hypothesis("H-2", "h")
    ben = connect(decided, "ben")
    assert "it is pending" in ben.review("P-2", agree=True).message
    assert "not found" in ben.review("P-9", agree=True).message.lower()
    stray = ben.gateway.apply([Mutation("review", "analysis", "AN-1", {"agrees": True})])
    assert "Only the verdict on a prediction" in stray.message
    vague = ben.gateway.apply([Mutation("review", "prediction", "P-1", {"agrees": "yes"})])
    assert "'agrees' is true or false" in vague.message


def test_an_agent_says_why_it_agrees(decided):
    bot = connect(decided, "bot-2", agent_rules=True)
    assert "Say why you agree" in bot.review("P-1", agree=True).message
    assert bot.review("P-1", agree=True, note="Recomputed it").status == "ok"


def test_a_dry_run_changes_nothing(decided):
    ben = connect(decided, "ben")
    assert ben.review("P-1", agree=True, dry_run=True).status == "ok"
    assert reviews(ben) == []


def test_several_verdicts_are_reviewed_at_once(decided):
    with connect(decided, "ana") as ana:
        ana.register_prediction("P-2", "accuracy", "> 0.9", hypothesis_ids=["H-1"])
        ana.record_run("AN-1", 0.93, observation_id="O-2", description="accuracy",
                       predictions=["P-2"], git_sha="abc1234")
        ana.set_prediction("P-2", status="confirmed", observed=0.93, adjudication_rationale={
            "text": "above", "evidence_refs": ["O-2"],
        })
    with connect(decided, "ben") as ben:
        result = ben.gateway.apply([
            Mutation("review", "prediction", pid, {"agrees": True}) for pid in ("P-1", "P-2")
        ])
        assert result.status == "ok", result.message
        assert review_queue(ben.gateway.graph) == []


# ── What a review is of ───────────────────────────────────────────


def test_a_review_lapses_when_the_verdict_changes_but_not_for_a_note(decided):
    with connect(decided, "ben") as ben:
        ben.review("P-1", agree=True)
    with connect(decided, "ana") as ana:
        ana.set_prediction("P-1", notes="Seeds 1 to 3")
        ana.set_prediction("P-1", adjudication_rationale={
            "text": "Below 0.03 for each seed", "evidence_refs": ["O-1"]})
        [review] = reviews(ana)
        assert counts(prediction(ana), review)
        ana.set_prediction("P-1", observed=0.0205)
        assert not counts(prediction(ana), review)
        assert waiting(ana)


def test_a_review_cannot_be_set_directly(decided):
    ben = connect(decided, "ben")
    result = ben.set_prediction("P-1", review={"by": "ben", "agrees": True})
    assert result.status == "error" and "review" in result.message
    refused = ben.register("review", id=None, agrees=True, prediction="P-1").message
    assert '"verb": "review"' in refused
    ben.review("P-1", agree=True)
    for change in ({"by": "cy"}, {"agrees": False, "note": "n"}, {"prediction": None}):
        assert ben.set("review", "R-P-1", **change).status == "error"


def test_the_history_shows_who_reviewed(decided):
    with connect(decided, "ben") as ben:
        ben.review("P-1", agree=False, note="Too few seeds")
    latest = connect(decided).history("P-1").data[0]
    assert (latest["operation"], latest["who"]) == ("review_prediction", "ben")
    assert latest["changes"]["review"] == [None, "R-P-1"]
    assert latest["changes"]["note"] == [None, "Too few seeds"]


def test_reviews_that_version_0_3_kept_with_the_prediction_still_count(decided):
    client = connect(decided, "ana")
    held = prediction(client)
    fields = ("status", "observed", "observed_uncertainty", "observed_bound", "adjudication_rationale")
    then = content_hash({**{f: getattr(held, f) for f in fields}, "terms": prediction_terms(held)})
    graph = client.gateway.graph._copy()
    assert awaiting_review(graph, held) == "ana"
    for agrees, waits in ((True, False), (False, False)):
        held.review = EarlierReview("ben", agrees, held.created, then, "looked")
        graph.predictions["P-1"] = held
        assert entity_to_dict(held)["review"]["by"] == "ben"
        found = [f.message for f in ep.epistemic.invariants.validate_all(graph)]
        assert (awaiting_review(graph, held) == "ana") is waits
        assert ("ben objects: looked" in found) is not agrees


def test_two_reviewers_at_once_both_get_through(decided):
    ben, cy = connect(decided, "ben"), connect(decided, "cy")
    ben.review("P-1", agree=True)
    late = cy.review("P-1", agree=False, note="Too few seeds")
    if late.status != "ok":     # both would have been called R-P-1: ask again, as the MCP server does
        assert connect(decided, "cy").review("P-1", agree=False, note="Too few seeds").status == "ok"
    assert {r.by for r in reviews(connect(decided))} == {"ben", "cy"}


def test_a_review_of_a_verdict_that_changed_meanwhile_is_a_conflict(decided):
    ben, ana = connect(decided, "ben"), connect(decided, "ana")
    ana.set_prediction("P-1", status="stressed", stress_criteria="close to the line",
                       adjudication_rationale={"text": "close", "evidence_refs": ["O-1"]})
    result = ben.review("P-1", agree=True)
    assert result.status == "conflict" and "status" in result.message
    assert connect(decided).get_prediction("P-1").data.review is None


# ── What a reviewer sees ──────────────────────────────────────────


def test_the_queue_lays_out_what_a_reviewer_needs(decided):
    [verdict] = review_queue(connect(decided).gateway.graph)
    assert (verdict.id, verdict.status, verdict.decided_by) == ("P-1", "confirmed", "ana")
    assert (verdict.claim, verdict.observed) == ("< 0.03", "0.021 ± 0.002")
    assert verdict.outcome.met is True
    assert verdict.reason == "Below 0.03 on every seed"
    [line] = verdict.evidence
    assert (line.id, line.value, line.recorded_by, line.cited) == ("O-1", "0.021 ± 0.002", "ana", True)
    assert verdict.hypotheses == [("H-1", "Label smoothing improves calibration")]
    assert verdict.evidence_kind == prediction(connect(decided)).evidence_kind.value
    data = format_verdict(verdict)
    assert data["outcome"] == {"met": True, "text": "observed 0.021 ± 0.002 is within the predicted < 0.03"}
    assert "reviews" not in data


def test_a_reviewed_verdict_leaves_the_queue_but_is_still_laid_out(decided):
    with connect(decided, "ben") as ben:
        ben.review("P-1", agree=True)
        assert review_queue(ben.gateway.graph, everything=True) == []
        assert prediction(ben).status == PredictionStatus.CONFIRMED
        [review] = lay_out(ben.gateway.graph, prediction(ben)).reviews
        assert review.by == "ben"


# ── Where an objection stands ─────────────────────────────────────


def state(client, identifier="R-P-1"):
    return state_of(client.gateway.graph, client.get_review(identifier).data)


def test_an_objection_says_where_it_stands(disputed):
    with connect(disputed, "ana") as ana:
        assert state(ana) == "open"
        ana.reply_to_review("R-P-1", "It is within the spread")
        assert state(ana) == "answered"
        assert objects(ana)                     # an answer does not settle it
        ana.transition_prediction("P-1", "stressed")
        assert state(ana) == "settled"
    with connect(disputed, "ben") as ben:
        ben.withdraw_review("R-P-1")
        assert state(ben) == "withdrawn"
        ben.review("P-1", agree=True, note="fine")
        assert [state(ben, review.id) for review in reviews(ben)] == ["withdrawn", None]


def test_the_evidence_for_a_hypothesis_shows_what_is_objected_to(disputed):
    with connect(disputed, "ben") as ben:
        ben.review("H-1", agree=False, note="Only on images")
    graph = connect(disputed).gateway.graph
    summary = evidence_summary(graph, "H-1")
    assert [(o.about, o.by, o.state) for o in summary.objections] == [
        ("H-1", "ben", "open"), ("P-1", "ben", "open"),
    ]
    assert describe_evidence(summary).endswith("Someone objects to H-1, P-1.")


# ── What a reviewer got themselves ────────────────────────────────


def about_values(client):
    return [
        (f.severity.name, f.message) for f in client.validate() if "agrees that it is" in f.message
    ]


@pytest.mark.parametrize("found, severity", [
    (0.021, None), (0.0235, None),          # within what 0.021 ± 0.002 leaves open
    (0.012, "INFO"), (0.05, "WARNING"), ("about the same", None),
])
def test_agreeing_with_another_value_in_hand_does_not_go_unnoticed(decided, found, severity):
    with connect(decided, "ben") as ben:
        assert ben.review("P-1", agree=True, note="Ran it again", found=found).data.found == found
        assert [level for level, _ in about_values(ben)] == ([severity] if severity else [])


def test_what_the_reviewer_found_is_told_with_the_finding(decided):
    with connect(decided, "ben") as ben:
        ben.review("P-1", agree=True, note="Ran it again", found=0.05)
        [(_, message)] = about_values(ben)
        assert message.startswith("ben agrees that it is confirmed, but found 0.05, not 0.021 (R-P-1)")
        assert "outside the predicted < 0.03" in message
    with connect(decided, "ana") as ana:
        ana.transition_prediction("P-1", "stressed")
        assert not about_values(ana)            # that was another verdict


def test_only_a_verdict_has_a_value_to_compare_with(decided):
    with connect(decided, "ben") as ben:
        refused = ben.review("H-1", agree=False, note="n", found=0.3)
        assert refused.status != "ok" and "say it in the note" in refused.message
