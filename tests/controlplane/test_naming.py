"""IDs for entities that are registered without one."""
from __future__ import annotations

import pytest

from episteme.controlplane.gateway import RESOURCE_SPECS, Mutation
from episteme.controlplane.naming import next_id
from .test_gateway_contract import make, ok


@pytest.mark.parametrize("taken, expected", [
    ([], "H-001"),
    (["H-001", "H-003"], "H-004"),
    (["H-1", "H-9"], "H-10"),
    (["H-099"], "H-100"),
    (["HYP12", "HYP7", "H-1"], "HYP13"),    # the style that is in use
    (["H-1", "H-2", "RUN-900"], "H-3"),
    (["dark-matter"], "H-001"),
    (["H-001", "H-002", "H-002-2"], "H-003"),
    (["7"], "H-001"),
])
def test_the_numbering_in_use_is_continued(taken, expected):
    assert next_id(taken, "H") == expected


def test_kinds_of_entities_are_told_apart_by_their_ids():
    prefixes = [spec.id_prefix for spec in RESOURCE_SPECS.values()]
    assert len(set(prefixes)) == len(prefixes)


def test_the_assigned_id_is_reported_and_kept():
    gw = make()
    result = ok(gw.register("hypothesis", {"statement": "h", "id": None}))
    assert result.data["resource"]["id"] == "H-001" and "'H-001'" in result.message
    assert gw.unsaved[0].payload["id"] == "H-001"
    batch = [Mutation("register", "hypothesis", payload={"statement": "x"})] * 2
    assert [i["resource"]["id"] for i in ok(gw.apply(batch)).data["items"]] == ["H-002", "H-003"]


def test_an_assigned_id_that_someone_else_took_is_a_conflict():
    """The caller has been told the ID, so it may not come to mean something else."""
    gw, other = make(), make()
    ok(gw.register("hypothesis", {"statement": "mine"}))
    ok(other.register("hypothesis", {"statement": "theirs"}))
    result = gw.rebase(other.graph)
    assert result.status == "error" and "H-001" in result.message
