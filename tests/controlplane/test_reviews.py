"""A second opinion on a verdict: who may give one, and what it settles."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.controlplane.gateway import Mutation
from episteme.epistemic.evidence import awaiting_review, current_review, verdict_hash
from episteme.epistemic.model import PredictionStatus
from episteme.views.review import format_verdict, review_queue

AWAITS = "awaits review by someone else"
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


def messages(client):
    return [f.message for f in client.validate()]


def prediction(client):
    return client.get_prediction("P-1").data


# ── When a verdict waits ──────────────────────────────────────────


def test_a_verdict_decided_alone_waits_for_someone_else(decided):
    client = connect(decided)
    assert f"Decided by 'ana', who also recorded all of the evidence: {AWAITS}" in messages(client)
    assert awaiting_review(client.gateway.graph, prediction(client)) == "ana"


def test_evidence_from_someone_else_is_enough(decided):
    with connect(decided, "ben") as ben:
        ben.register_observation("O-2", "ECE, rerun", 0.022, DAY, predictions=["P-1"])
    assert not any(AWAITS in m for m in messages(connect(decided)))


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
        assert result.message == "Agreed with the verdict on 'P-1'"
        review = result.data.review
        assert (review.by, review.agrees, review.note) == ("ben", True, None)
        assert review.verdict == verdict_hash(result.data)
        assert not any(AWAITS in m for m in messages(ben))


def test_a_disagreement_stays_on_record_until_the_verdict_changes(decided):
    with connect(decided, "ben") as ben:
        assert ben.review("P-1", agree=False, note="One seed is an outlier").status == "ok"
        assert "'ben' disagrees with this verdict: One seed is an outlier" in messages(ben)
        assert not any(AWAITS in m for m in messages(ben))
    with connect(decided, "ana") as ana:
        ana.set_prediction("P-1", adjudication_rationale={
            "text": "Below 0.03 on every seed, the outlier included", "evidence_refs": ["O-1"],
        })
        found = messages(ana)
        assert not any("disagrees" in m for m in found)
        assert any(AWAITS in m for m in found)


@pytest.mark.parametrize("name, agree, note, says", [
    (None, True, "fine", "needs the name of whoever gives it"),
    ("ana", True, "fine", "'ana' decided P-1 or recorded evidence on it"),
    ("ben", False, None, "Say why you disagree"),
    ("ben", False, "   ", "Say why you disagree"),
])
def test_a_review_is_refused(decided, name, agree, note, says):
    client = connect(decided, name)
    result = client.review("P-1", agree=agree, note=note)
    assert result.status == "error" and says in result.message
    assert prediction(client).review is None


def test_evidence_recorded_by_the_reviewer_rules_them_out(decided):
    with connect(decided, "ben") as ben:
        ben.register_observation("O-2", "ECE, rerun", 0.022, DAY, predictions=["P-1"])
        assert "recorded evidence on it" in ben.review("P-1", agree=True).message


def test_only_a_verdict_can_be_reviewed(decided):
    with connect(decided, "ana") as ana:
        ana.register_prediction("P-2", "ECE", "< 0.05")
        ana.register_hypothesis("H-2", "h")
    ben = connect(decided, "ben")
    assert "it is pending" in ben.review("P-2", agree=True).message
    assert "not found" in ben.review("P-9", agree=True).message.lower()
    stray = ben.gateway.apply([Mutation("review", "hypothesis", "H-2", {"agrees": True})])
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
    assert prediction(ben).review is None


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
        assert current_review(prediction(ana)) is not None
        ana.set_prediction("P-1", observed=0.0205)
        assert prediction(ana).review is not None
        assert current_review(prediction(ana)) is None
        assert any(AWAITS in m for m in messages(ana))


def test_a_review_cannot_be_set_directly(decided):
    ben = connect(decided, "ben")
    result = ben.set_prediction("P-1", review={"by": "ben", "agrees": True})
    assert result.status == "error" and "review" in result.message


def test_the_history_shows_who_reviewed(decided):
    with connect(decided, "ben") as ben:
        ben.review("P-1", agree=False, note="Too few seeds")
    latest = connect(decided).history("P-1").data[0]
    assert (latest["operation"], latest["who"]) == ("review_prediction", "ben")
    assert latest["changes"]["review"][1]["note"] == "Too few seeds"


def test_reviews_made_at_the_same_time_as_a_new_verdict_conflict(decided):
    ben, ana = connect(decided, "ben"), connect(decided, "ana")
    ana.set_prediction("P-1", status="stressed", stress_criteria="close to the line",
                       adjudication_rationale={"text": "close", "evidence_refs": ["O-1"]})
    ana.save()
    assert ben.review("P-1", agree=True).status == "ok"
    with pytest.raises(ep.SaveConflictError):
        ben.save()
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
    data = format_verdict(verdict)
    assert data["outcome"] == {"met": True, "text": "observed 0.021 ± 0.002 is within the predicted < 0.03"}
    assert "review" not in data


def test_a_reviewed_verdict_leaves_the_queue_but_is_still_laid_out(decided):
    with connect(decided, "ben") as ben:
        ben.review("P-1", agree=True)
        assert review_queue(ben.gateway.graph, everything=True) == []
        assert prediction(ben).status == PredictionStatus.CONFIRMED
