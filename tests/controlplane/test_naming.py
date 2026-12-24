"""IDs for entities that are registered without one."""
from __future__ import annotations

import re

import pytest

from episteme.controlplane.gateway import RESOURCE_SPECS, Mutation
from episteme.epistemic.naming import name_from, new_id
from .test_gateway_contract import make, ok

CODE = "[2-9b-z]{4}"


@pytest.mark.parametrize("text, name", [
    ("Farm runoff lowers the oxygen in the lake", "farm-runoff-lowers-oxygen"),
    ("The d* data validate each of the six fixed constants", "data-validate-six-fixed"),
    ("Van der Marck's rule holds", "van-der-marcks-rule"),
    ("Größe der Körner über der Schwelle", "grosse-der-korner-uber"),
    ("MAPE (%) over 17 metals, recomputed", "mape-metals-recomputed"),
    ("CO2 and H2O", "co2-h2o"),
    ("Oxygen, oxygen and more oxygen", "oxygen"),
    ("a" * 50, "a" * 32),
    ("internationalization misunderstandings counterproductive", "internationalization"),
    ("1.5/(z-1) at z = 13.7", ""),
    ("\u6e56\u6cca", ""),
    ("", ""),
])
def test_a_name_is_made_of_the_telling_words(text, name):
    assert name_from(text) == name


def test_numbers_tell_a_series_apart_when_the_words_do_not():
    taken = set()
    for expected in ("P-yield-bar", "P-yield-20-bar", "P-yield-30-bar"):
        number = {"P-yield-bar": 10}.get(expected) or int(expected.split("-")[2])
        found = new_id("P", f"yield at {number} bar", taken.__contains__)
        assert found == expected
        taken.add(found)


def test_a_name_that_is_taken_gets_a_code():
    found = new_id("H", "Farm runoff", {"H-farm-runoff"}.__contains__)
    assert re.fullmatch(f"H-farm-runoff-{CODE}", found)
    assert re.fullmatch(f"H-{CODE}", new_id("H", "z = 13.7", set().__contains__))


def test_a_code_that_is_taken_is_not_used_either():
    asked = []

    def taken(identifier):
        asked.append(identifier)
        return len(asked) < 4

    assert new_id("H", "Farm runoff", taken) == asked[-1] and len(asked) == 4


def test_kinds_of_entities_are_told_apart_by_their_ids():
    prefixes = [spec.id_prefix for spec in RESOURCE_SPECS.values()]
    assert len(set(prefixes)) == len(prefixes)


@pytest.mark.parametrize("resource, fields, expected", [
    ("analysis", {"path": "scripts/fit_curve.py"}, "AN-fit-curve"),
    ("analysis", {"command": "make figures"}, "AN-make-figures"),
    ("parameter", {"name": "Lindemann constant", "value": 0.1}, "PAR-lindemann-constant"),
    ("prediction", {"observable": "Dissolved oxygen", "predicted": "< 5"}, "P-dissolved-oxygen"),
    ("observation", {"description": "Oxygen by the shore", "value": 3, "date": "2026-01-01"},
     "OBS-oxygen-shore"),
    ("acceptance", {"source": "hypotheses/H-farm-runoff", "finding": "f", "reason": "r"},
     "AC-farm-runoff"),
])
def test_what_an_entity_is_named_after(resource, fields, expected):
    assert ok(make().register(resource, fields)).data["resource"]["id"] == expected


def test_the_assigned_id_is_reported_and_kept():
    gw = make()
    result = ok(gw.register("hypothesis", {"statement": "Runoff matters", "id": None}))
    assert result.data["resource"]["id"] == "H-runoff-matters"
    assert "'H-runoff-matters'" in result.message
    assert gw.unsaved[0].payload["id"] == "H-runoff-matters"
    batch = [Mutation("register", "hypothesis", payload={"statement": "x"})] * 2
    first, second = (i["resource"]["id"] for i in ok(gw.apply(batch)).data["items"])
    assert first != second and all(re.fullmatch(f"H-{CODE}", each) for each in (first, second))


def test_an_assigned_id_that_someone_else_took_is_a_conflict():
    """The caller has been told the ID, so it may not come to mean something else."""
    gw, other = make(), make()
    ok(gw.register("hypothesis", {"statement": "Runoff"}))
    ok(other.register("hypothesis", {"statement": "Runoff"}))
    result = gw.rebase(other.graph)
    assert result.status == "error" and "H-runoff" in result.message
    assert result.data == {"name_taken": "H-runoff"}


def test_a_chosen_id_that_someone_else_took_is_not_put_down_to_the_name():
    gw, other = make(), make()
    ok(gw.register("hypothesis", {"id": "H-1", "statement": "mine"}))
    ok(other.register("hypothesis", {"id": "H-1", "statement": "theirs"}))
    result = gw.rebase(other.graph)
    assert result.status == "error" and result.data is None
