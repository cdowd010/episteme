"""Records written by released versions still open, and mean the same.

Each folder in ``tests/stored`` is a project written by the version that it is
named after, with every kind of entity in it.
"""
from __future__ import annotations

from pathlib import Path
import shutil

import pytest

import episteme as ep
from episteme.epistemic.codec import COLLECTIONS
from episteme.epistemic.evidence import evidence_drift
from episteme.epistemic.reviews import counts
from episteme.epistemic.types import Severity

STORED = Path(__file__).parent.parent / "stored"


@pytest.fixture(params=sorted(path.name for path in STORED.iterdir()))
def client(request, tmp_path):
    shutil.copytree(STORED / request.param, tmp_path / "project")
    return ep.connect(workspace=tmp_path / "project", agent_id="ann")


def test_nothing_looks_altered(client):
    assert all(getattr(client.gateway.graph, name) for name in COLLECTIONS.values())
    findings = client.validate(include_accepted=True)
    assert not [f.message for f in findings if f.severity == Severity.CRITICAL]


def test_what_people_decided_still_holds(client):
    graph = client.gateway.graph
    agreed = graph.reviews["R-P-more"]
    assert counts(graph.predictions["P-more"], agreed)
    for prediction in graph.predictions.values():
        rationale = prediction.adjudication_rationale
        assert rationale is None or not evidence_drift(graph, rationale)
    [accepted] = [f for f in client.validate(include_accepted=True) if f.accepted]
    assert accepted.accepted == "One tank leaked, to be repeated"


def test_work_goes_on_from_there(client):
    before = len(client.history(limit=None).data)
    client.set("prediction", "P-more", notes="Sampled weekly")
    client.set("observation", "OBS-lake", notes="At noon")
    assert len(client.history(limit=None).data) == before + 2
    test_nothing_looks_altered(client)
