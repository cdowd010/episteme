"""What someone who comes back to a project is told first."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import episteme as ep
from episteme.client import EpistemeClientError
from episteme.interfaces.standing import where_it_stands


@pytest.fixture
def project(tmp_path):
    """'ann' has a hypothesis and a prediction from it, and has gone away since."""
    with ep.connect(workspace=tmp_path, agent_id="ann") as ann:
        ann.register_hypothesis("H-1", "Runoff feeds the algae")
        ann.register_prediction("P-1", "algae", "> 5", hypothesis_ids=["H-1"])
    return tmp_path


def as_(project, name):
    return ep.connect(workspace=project, agent_id=name)


def for_you(project, name="ann", since=None):
    sections = where_it_stands(as_(project, name), since).sections
    return [line for section in sections if section.title == "For you" for line in section.lines]


def test_nothing_is_said_when_nothing_happened(project):
    assert for_you(project) == [] == for_you(project, "newcomer") == for_you(project, None)
    assert where_it_stands(as_(project, "ann")).sections[0].title == "Hypotheses"


def test_what_others_did_to_your_work_comes_first(project):
    with as_(project, "ben") as ben:
        ben.register_observation("O-1", "algae in May", 9, predictions=["P-1"])
        ben.register_hypothesis("H-2", "Something else altogether")
        ben.register_prediction("P-2", "algae in winter", "< 1", hypothesis_ids=["H-1"])
        ben.set_prediction("P-2", status="refuted", observed=3, adjudication_rationale="Far above")
    assert where_it_stands(as_(project, "ann")).sections[0].title == "For you"
    verdict, evidence = for_you(project)
    assert (verdict.id, verdict.text) == ("P-2", "ben: update prediction, now refuted")
    assert verdict.detail.startswith("bears on your H-1, 20")
    assert (evidence.id, evidence.text) == ("O-1", "ben: register observation")
    assert evidence.detail.startswith("bears on your P-1, 20")
    assert for_you(project, "ben") == []


def test_it_starts_from_your_own_last_change_or_from_when_you_say(project):
    before = datetime.now(timezone.utc)
    with as_(project, "ben") as ben:
        ben.set_prediction("P-1", notes="Sampled weekly")
    with as_(project, "ann") as ann:
        ann.set_hypothesis("H-1", notes="Seen")
    assert for_you(project) == []
    assert [line.id for line in for_you(project, since=before.isoformat())] == ["P-1"]
    assert [line.id for line in for_you(project, since=before.date().isoformat())] == ["P-1"]
    assert for_you(project, since=(before + timedelta(hours=1)).isoformat()) == []
    with pytest.raises(EpistemeClientError, match="'last week' is not a date"):
        for_you(project, since="last week")


def test_what_was_saved_late_does_not_hide_what_was_made_after_it(project):
    with as_(project, "cy") as slow:
        slow.register_hypothesis("H-9", "Made first, saved last")
        before = datetime.now(timezone.utc).isoformat()
        with as_(project, "ben") as ben:
            ben.set_prediction("P-1", notes="Sampled weekly")
    with as_(project, "ann") as ann:
        assert [entry["id"] for entry in ann.gateway.history().data["items"]][:2] == ["H-9", "P-1"]
    assert [line.id for line in for_you(project, since=before)] == ["P-1"]


def test_an_objection_is_there_until_it_is_answered_and_the_answer_too(project):
    with as_(project, "ben") as ben:
        ben.review("H-1", agree=False, note="Says nothing about winter")
    with as_(project, "ann") as ann:
        ann.set_hypothesis("H-1", notes="Busy with something else")
    [open_] = for_you(project)
    assert open_.id == "R-H-1" and "ben objects to H-1" in open_.text and "`reply`" in open_.detail
    assert [line.id for line in for_you(project, "ben")] == ["H-1"]     # it changed since
    with as_(project, "ann") as ann:
        ann.reply_to_review("R-H-1", "It is about summer")
    assert for_you(project) == []
    [answered] = for_you(project, "ben")
    assert "ann replied: It is about summer" in answered.detail and "withdrawn" in answered.detail


def test_since_shows_everything_that_changed_from_then_on(project):
    with as_(project, "ben") as ben:
        for number in range(9):
            ben.register_dead_end(f"DE-{number}", f"try {number}", "did not work")

    def recent(since=None):
        [section] = [s for s in where_it_stands(as_(project, "cy"), since).sections
                     if s.title == "Recent changes"]
        return len(section.lines) + section.more

    assert recent() == 5 and recent("2020-01-01") == 11
