"""The brief: where a project stands, in what someone arriving needs first."""
from __future__ import annotations

from datetime import datetime, timedelta

import episteme as ep
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.types import Finding, Severity
from episteme.views.brief import brief, format_brief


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
        "P-1", "update prediction", f"{local:%Y-%m-%d %H:%M} ana")
    if local.utcoffset() != timedelta(hours=5):
        assert not first.detail.startswith("2026-12-23 10:15")
    assert (second.id, second.text, second.detail) == ("", "restore snapshot", "")
