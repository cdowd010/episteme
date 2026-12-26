"""What someone else's work says goes on record as such, without a made-up value."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.epistemic.criteria import describe_observed
from episteme.epistemic.types import SourceRead
from episteme.views.brief import brief
from episteme.views.review import lay_out

PAPER = "arXiv:2202.11993"


@pytest.fixture
def client(tmp_path):
    with ep.connect(workspace=tmp_path, agent_id="ann", raise_on_error=False) as session:
        session.register_hypothesis("H-1", "The method carries over")
        session.register_prediction("P-1", "contrast", "< 1e-8", hypothesis_ids=["H-1"])
        yield session


def test_a_finding_from_a_paper_needs_no_value(client):
    result = client.register_observation(
        "O-1", "The method is described there", source=PAPER, source_read="abstract",
        predictions=["P-1"],
    )
    assert result.status == "ok", result.message
    assert (result.data.value, result.data.source_read) == (None, SourceRead.ABSTRACT)
    assert describe_observed(result.data) == "no value given"
    later = client.set_observation("O-1", source_read="full")
    assert later.status == "ok", later.message


@pytest.mark.parametrize("fields, says", [
    ({}, "needs a value"),
    ({"source": "code/fit.py"}, "needs a value"),
    ({"source_read": "full"}, "give the source"),
    ({"source_read": "full", "source": " ", "value": 3}, "give the source"),
    ({"source_read": "skimmed", "source": PAPER}, "skimmed"),
])
def test_a_value_is_not_forgotten_unnoticed(client, fields, says):
    result = client.register_observation("O-1", "something", **fields)
    assert result.status != "ok" and says in result.message
    assert client.get_observation("O-1").status != "ok"


def test_a_value_cannot_be_taken_away(client):
    client.register_observation("O-1", "measured", 3)
    result = client.set_observation("O-1", value=None)
    assert result.status != "ok" and "needs a value" in result.message


def test_a_run_still_has_to_say_what_came_out(client):
    client.register_analysis("AN-1", path="fit.py")
    result = client.record_run("AN-1", None, description="it ran")
    assert result.status != "ok"


def test_those_who_judge_the_evidence_are_told_how_far_it_was_read(client):
    client.register_observation(
        "O-1", "They hold it", source=PAPER, source_read="secondhand", predictions=["P-1"],
    )
    [waiting] = [
        section for section in brief(client.gateway.graph).sections
        if section.title == "Awaiting a verdict"
    ]
    assert waiting.lines[0].detail.startswith("observed O-1 no value given")
    client.set_prediction("P-1", status="inconclusive", adjudication_rationale={
        "text": "Only hearsay", "evidence_refs": ["O-1"],
    })
    [line] = lay_out(client.gateway.graph, client.gateway.graph.predictions["P-1"]).evidence
    assert (line.value, line.source, line.source_read) == ("no value given", PAPER, "secondhand")
