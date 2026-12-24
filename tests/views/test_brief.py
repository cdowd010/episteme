"""The brief: where a project stands, in what someone arriving needs first."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import episteme as ep
from episteme.epistemic.codec import content_hash
from episteme.epistemic.evidence import prediction_terms
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.model import EarlierReview
from episteme.epistemic.types import Finding, Severity
from episteme.views.brief import brief, format_brief, local_time


def session():
    client = ep.connect(graph=EpistemicGraph(), agent_id="ana", raise_on_error=True)
    client.register_hypothesis("H-1", "Label smoothing improves calibration")
    return client


def sections(summary):
    return {section.title: section for section in summary.sections}


def test_an_empty_project_has_nothing_but_a_headline():
    summary = brief(EpistemicGraph())
    assert summary.headline == "0 hypotheses; 0 predictions."
    assert summary.health == "HEALTHY" and summary.sections == []
    assert format_brief(summary) == {"headline": summary.headline, "health": "HEALTHY"}


def test_predictions_are_sorted_by_what_they_wait_for():
    client = session()
    client.register_prediction("P-1", "ECE", "< 0.03", hypothesis_ids=["H-1"])
    client.register_prediction("P-2", "accuracy drop", "at most 0.005", hypothesis_ids=["H-1"])
    client.register_prediction("P-3", "ECE, two runs", "< 0.03", hypothesis_ids=["H-1"])
    client.register_observation("O-1", "drop", 0.003, predictions=["P-2"])
    client.register_observation("O-2", "ECE", 0.02, predictions=["P-3"])
    client.register_observation("O-3", "ECE", 0.025, uncertainty=0.001, predictions=["P-3"])
    found = sections(brief(client.gateway.graph))
    [waiting] = found["Awaiting evidence"].lines
    assert (waiting.id, waiting.text, waiting.detail) == ("P-1", "ECE: < 0.03", "H-1")
    first, second = found["Awaiting a verdict"].lines
    assert (first.id, first.detail) == ("P-2", "observed 0.003 is within the predicted ≤ 0.005")
    assert (second.id, second.detail) == ("P-3", "observed O-2 0.02, O-3 0.025 ± 0.001")


def test_hypotheses_in_play_come_with_their_evidence():
    client = session()
    client.register_hypothesis("H-2", "Mixup helps too")
    client.register_hypothesis("H-3", "Bigger models are calibrated")
    client.transition_hypothesis("H-2", "deferred")
    client.transition_hypothesis("H-3", "retracted")
    client.register_prediction("P-1", "ECE", "< 0.03", hypothesis_ids=["H-1"])
    lines = sections(brief(client.gateway.graph))["Hypotheses"].lines
    assert [(line.id, line.detail) for line in lines] == [
        ("H-1", "1 open"), ("H-2", "deferred. No predictions"),
    ]


def test_aims_dead_ends_and_verdicts_awaiting_review():
    client = session()
    client.register_objective("OBJ-1", "Calibrated models", "goal", success_criteria="ECE < 0.03")
    client.register_objective("OBJ-2", "Old aim", "exploratory")
    client.transition_objective("OBJ-2", "abandoned")
    client.register_dead_end("DE-1", "Mixup", "Made it worse")
    client.register_dead_end("DE-2", "Dropout", "No change")
    client.transition_dead_end("DE-2", "resolved")
    client.register_prediction("P-1", "ECE", "< 0.03", hypothesis_ids=["H-1"])
    client.register_observation("O-1", "ECE", 0.02, predictions=["P-1"])
    client.set_prediction("P-1", status="confirmed", observed=0.02, adjudication_rationale={
        "text": "below", "evidence_refs": ["O-1"],
    })
    summary = brief(client.gateway.graph)
    found = sections(summary)
    assert [line.id for line in found["Aims"].lines] == ["OBJ-1"]
    assert [line.id for line in found["Dead ends"].lines] == ["DE-1"]
    [review] = found["Awaiting review"].lines
    assert (review.text, review.detail) == ("confirmed by ana", "ECE: < 0.03, observed 0.02")
    assert summary.headline == (
        "1 hypothesis; 1 prediction: 1 confirmed; 1 verdict awaits review."
    )


def refuted(client, pid, hypothesis, observed=0.5, **fields):
    client.register_prediction(pid, "ECE", "< 0.03", hypothesis_ids=[hypothesis], **fields)
    client.register_observation(f"O-{pid}", "ECE", observed, predictions=[pid])
    client.set_prediction(pid, status="refuted", observed=observed, adjudication_rationale={
        "text": "Above the line on every seed.", "evidence_refs": [f"O-{pid}"],
    })


def test_what_was_found_comes_first_the_latest_on_top():
    client = session()
    client.register_objective("OBJ-1", "Calibrated models", "goal", success_criteria="ECE < 0.03")
    for did, day in (("D-1", 1), ("D-2", 3), ("D-3", 2), ("D-4", 4)):
        client.register_discovery(did, f"Found on day {day}", f"2026-12-0{day}", "word " * 100, "Big")
    client.transition_discovery("D-1", "integrated")
    client.transition_discovery("D-4", "archived")
    summary = brief(client.gateway.graph)
    assert [section.title for section in summary.sections][:3] == ["Discoveries", "Aims", "Hypotheses"]
    lines = summary.sections[0].lines
    assert [line.id for line in lines] == ["D-2", "D-3", "D-1"]
    assert lines[0].detail.startswith("2026-12-03: word word")
    assert lines[0].detail.endswith("word …") and len(lines[0].detail) < 220


def test_dropped_hypotheses_are_counted_and_come_with_the_reason():
    client = session()
    for number in range(2, 6):
        client.register_hypothesis(f"H-{number}", f"Idea {number}", source="Smith 2024, sec. 2")
    client.transition_hypothesis("H-2", "retracted")
    for pid in ("P-1", "P-2", "P-3"):
        refuted(client, pid, "H-4")
    client.transition_hypothesis("H-4", "retracted")
    client.set_hypothesis("H-3", status="revised", superseded_by="H-5")
    summary = brief(client.gateway.graph)
    dropped = sections(summary)["Dropped or replaced"].lines
    assert [(line.id, line.detail) for line in dropped] == [
        ("H-4", "P-1 refuted: observed 0.5 is outside the predicted < 0.03; "
                "P-2 refuted: observed 0.5 is outside the predicted < 0.03; 1 more refuted"),
        ("H-2", "retracted, though no prediction was refuted"),
        ("H-3", "replaced by H-5"),
    ]
    assert dropped[0].source == "Smith 2024, sec. 2"
    held = sections(summary)["Hypotheses"].lines
    assert [(line.id, line.source) for line in held] == [("H-1", ""), ("H-5", "Smith 2024, sec. 2")]
    assert format_brief(summary)["hypotheses"][1]["source"] == "Smith 2024, sec. 2"
    assert summary.headline.startswith("5 hypotheses, 3 dropped or replaced; 3 predictions: 3 refuted")


def test_a_refutation_that_numbers_cannot_show_is_told_in_words():
    client = session()
    client.register_prediction(
        "P-1", "shape", "a peak at the front", hypothesis_ids=["H-1"],
        refutation_criteria="No peak",
    )
    client.register_observation("O-1", "The curve is flat", "flat", predictions=["P-1"])
    client.set_prediction("P-1", status="refuted", observed="flat", adjudication_rationale={
        "text": "There is no peak anywhere.", "evidence_refs": ["O-1"],
    })
    client.transition_hypothesis("H-1", "retracted")
    [line] = sections(brief(client.gateway.graph))["Dropped or replaced"].lines
    assert line.detail == "P-1 refuted: There is no peak anywhere."


def test_open_objections_say_who_objects_to_what_and_who_has_to_answer():
    client = session()
    refuted(client, "P-1", "H-1")
    refuted(client, "P-2", "H-1")
    ben = ep.connect(graph=client.gateway.graph, agent_id="ben", raise_on_error=True)
    ben.review("P-1", agree=False, note="The seeds were not independent")
    ben.review("H-1", agree=False, note="Nobody has defined calibration")
    ana = ep.connect(graph=ben.gateway.graph, agent_id="ana", raise_on_error=True)
    ana.reply_to_review("R-H-1", "ECE with 15 bins")
    ben = ep.connect(graph=ana.gateway.graph, agent_id="ben", raise_on_error=True)
    summary = brief(ben.gateway.graph)
    lines = sections(summary)["Open objections"].lines
    assert [(line.id, line.text, line.detail) for line in lines] == [
        ("R-H-1", "ben objects to H-1: Nobody has defined calibration",
         "ana replied: ECE with 15 bins"),
        ("R-P-1", "ben objects to P-1: The seeds were not independent", "ana has not replied"),
    ]
    assert "2 open objections" in summary.headline
    findings = [f for f in ben.validate() if f.severity == Severity.WARNING]
    assert any(" objects " in f.message for f in findings)
    assert any("awaits review" in f.message for f in findings)
    shown = sections(brief(ben.gateway.graph, findings))["Problems"].lines
    assert shown and not any("objects" in line.text or "awaits" in line.text for line in shown)
    ben.withdraw_review("R-H-1")
    assert "1 open objection." in brief(ben.gateway.graph).headline


def test_an_objection_that_version_0_3_kept_with_the_prediction_is_open_too():
    client = session()
    refuted(client, "P-1", "H-1")
    graph = client.gateway.graph
    held = graph.predictions["P-1"]
    then = content_hash({
        **{name: getattr(held, name) for name in (
            "status", "observed", "observed_uncertainty", "observed_bound", "adjudication_rationale",
        )},
        "terms": prediction_terms(held),
    })
    graph.predictions["P-1"].review = EarlierReview(
        agrees=False, by="ben", date=date(2026, 12, 1), verdict=then, note="Too few seeds",
    )
    [line] = sections(brief(graph))["Open objections"].lines
    assert (line.id, line.text) == ("P-1", "ben objects to P-1: Too few seeds")


def test_every_prediction_is_counted_in_the_headline():
    client = session()
    for pid, status in (("P-1", None), ("P-2", "not_yet_testable"), ("P-3", None)):
        client.register_prediction(pid, "ECE", "< 0.03", hypothesis_ids=["H-1"])
        if status:
            client.transition_prediction(pid, status)
    client.register_prediction("P-4", "ECE", "< 0.02", hypothesis_ids=["H-1"], supersedes="P-3")
    client.register_observation("O-1", "ECE", 0.0301, uncertainty=0.01, predictions=["P-1"])
    client.set_prediction("P-1", status="inconclusive", adjudication_rationale={
        "text": "Too noisy", "evidence_refs": ["O-1"],
    })
    summary = brief(client.gateway.graph)
    assert summary.headline == (
        "1 hypothesis; 4 predictions: 1 inconclusive, 1 pending, 1 superseded, 1 not yet testable."
    )
    [line] = sections(summary)["Inconclusive"].lines
    assert line.id == "P-1" and "0.0301 ± 0.01" in line.detail


def test_problems_alike_are_one_line_and_information_is_left_out():
    findings = [
        Finding(Severity.WARNING, f"assumptions/A-{n}", "no falsifiable consequence")
        for n in range(1, 8)
    ] + [
        Finding(Severity.CRITICAL, "predictions/P-1", "rests on a retracted hypothesis"),
        Finding(Severity.INFO, "hypotheses/H-1", "just so you know"),
    ]
    summary = brief(EpistemicGraph(), findings)
    lines = sections(summary)["Problems"].lines
    assert [(line.id, line.text) for line in lines] == [
        ("WARNING", "no falsifiable consequence"), ("CRITICAL", "rests on a retracted hypothesis"),
    ]
    assert lines[0].detail == "A-1, A-2, A-3, A-4, A-5 and 2 more"
    assert summary.health == "CRITICAL" and summary.headline.endswith("; 1 critical problem.")


def test_long_sections_say_how_many_they_left_out():
    client = session()
    for number in range(12):
        client.register_prediction(f"P-{number:02}", "x", 1, hypothesis_ids=["H-1"])
    summary = brief(client.gateway.graph, shown=5)
    section = sections(summary)["Awaiting evidence"]
    assert (len(section.lines), section.more) == (5, 7)
    data = format_brief(summary)
    assert len(data["awaiting_evidence"]) == 5 and data["more_awaiting_evidence"] == 7


def test_recent_changes_say_what_who_and_when_in_local_time():
    when = "2026-12-23T10:15:42+05:00"
    recent = [{"when": when, "who": "ana", "operation": "update_prediction", "id": "P-1"},
              {"operation": "restore_snapshot"}]
    first, second = sections(brief(EpistemicGraph(), recent=recent))["Recent changes"].lines
    local = datetime.fromisoformat(when).astimezone()
    assert (first.id, first.text, first.detail) == (
        "P-1", "update prediction", f"{local_time(when)} ana")
    assert first.detail.startswith(f"{local:%Y-%m-%d %H:%M} UTC")
    if local.utcoffset() != timedelta(hours=5):
        assert not first.detail.startswith("2026-12-23 10:15")
    assert (second.id, second.text, second.detail) == ("", "restore snapshot", "")
