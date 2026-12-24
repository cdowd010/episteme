"""Writing to a graph whose collections are fetched from storage as needed."""
from __future__ import annotations

from collections.abc import Mapping

import pytest

from episteme.adapters import SchemaPayloadValidator
from episteme.controlplane.factory import build_gateway
from episteme.epistemic import naming
from episteme.epistemic.codec import COLLECTIONS
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.links import outgoing

from epistemic._graphs import random_graph


class Stored(Mapping):
    """A collection that must not be gone through whole. Counts what is read."""

    def __init__(self, resource, records):
        self._records = records
        self._links = {}
        self.read = set()
        for identifier, record in records.items():
            for name, kind, other in outgoing(resource, record):
                self._links.setdefault((kind, other), []).append((identifier, name))

    def __getitem__(self, key):
        self.read.add(key)
        return self._records[key]

    def __iter__(self):
        raise AssertionError("A write went through a whole collection")

    def __len__(self):
        return len(self._records)

    def likely(self, pieces):
        return iter(sorted(self._records))

    def saying(self, words):
        return iter(sorted(self._records))

    def near(self, starts, most):
        return iter(sorted(self._records))

    def expect(self, identifier):
        pass

    def referrers(self, target):
        return self._links.get(target, [])


def stored(graph):
    held = EpistemicGraph(version=graph.version, **{
        attr: Stored(resource, dict(getattr(graph, attr).items()))
        for resource, attr in COLLECTIONS.items()
    })
    held.last_sequence = graph.last_sequence
    return held


WRITES = {
    "register everything": [
        ("register", "parameter", {"name": "n", "value": 1}),
        ("register", "analysis", {"uses_parameters": ["PAR-1"], "path": "fit.py"}),
        ("register", "assumption", {"statement": "a", "type": "empirical", "depends_on": ["A-1"]}),
        ("register", "objective", {"title": "t", "kind": "goal"}),
        ("register", "hypothesis", {"statement": "h", "assumptions": ["A-1"], "depends_on": ["H-1"]}),
        ("register", "prediction", {
            "observable": "o", "predicted": 1, "hypothesis_ids": ["H-1"], "tests_assumptions": ["A-1"],
        }),
        ("register", "observation", {
            "description": "d", "date": "2026-01-01", "value": 1, "predictions": ["P-3"],
        }),
        ("register", "dead_end", {"title": "t", "description": "d", "related_hypotheses": ["H-1"]}),
        ("register", "discovery", {"title": "t", "date": "2026-01-01", "summary": "s", "impact": "i"}),
        ("register", "experiment", {"title": "t", "predictions_tested": ["P-3"]}),
        ("register", "acceptance", {"source": "hypotheses/H-1", "finding": "f", "reason": "r"}),
    ],
    "edit": [
        ("set", "assumption", "A-1", {"criticality": "load_bearing"}),
        ("set", "hypothesis", "H-1", {"notes": "n"}),
        ("set", "prediction", "P-3", {"notes": "n"}),
        ("set", "parameter", "PAR-1", {"value": 7}),
        ("transition", "objective", "OB-2", {"status": "deferred"}),
        ("record_result", "analysis", "AN-1", {"result": 1}),
    ],
    **{
        f"remove a {resource}": [("remove", resource, None, {})] for resource in COLLECTIONS
        if resource != "acceptance"
    },
}


@pytest.fixture(scope="module")
def graph():
    made = random_graph(3, size=30)
    gateway = build_gateway(made)
    for resource, payload in (
        ("assumption", {"id": "A-LONE", "statement": "a", "type": "empirical"}),
        ("independence_group", {
            "id": "IG-LONE", "label": "g", "assumption_lineage": ["A-LONE"],
        }),
    ):
        assert gateway.register(resource, payload).status == "ok"
    return gateway.graph


@pytest.mark.parametrize("name", WRITES)
def test_a_write_reads_what_it_touches_and_does_what_it_does_in_memory(graph, name, monkeypatch):
    monkeypatch.setattr(naming, "choices", lambda letters, k: letters[:k])
    outcomes = {}
    for verb, resource, *identifier, payload in WRITES[name]:
        for each in identifier if any(identifier) else _targets(graph, verb, resource):
            results = []
            for held in (graph, stored(graph)):
                gateway = build_gateway(
                    held, payload_validator=SchemaPayloadValidator(), agent_id="someone new"
                )
                result = gateway.apply([{
                    "verb": verb, "resource": resource, "identifier": each, "payload": payload,
                }])
                results.append((
                    result.status, result.message, result.data, sorted(map(repr, result.findings)),
                ))
            assert results[0] == results[1]
            outcomes.setdefault((verb, resource), []).append(results[0][:2])
    for write, found in outcomes.items():
        assert "ok" in dict(found), (write, found)


def _targets(graph, verb, resource):
    return [None] if verb == "register" else list(getattr(graph, COLLECTIONS[resource]))
