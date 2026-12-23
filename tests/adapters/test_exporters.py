"""Exports of the whole graph."""
from __future__ import annotations

import csv
import io
import json

import pytest

import episteme as ep
from episteme.adapters import CsvExporter, DirectorySink, JsonExporter, JsonRepository
from episteme.controlplane.export import export
from episteme.epistemic.codec import ENTITY_TYPES
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.ports import Artifact


def tables(graph):
    return {
        page.name: list(csv.DictReader(io.StringIO(page.content)))
        for page in CsvExporter().export(graph)
    }


def test_csv_has_a_row_for_every_entity(base_graph):
    exported = tables(base_graph)
    assert len(exported) == len(ENTITY_TYPES)
    for name, rows in exported.items():
        collection = getattr(base_graph, name.removesuffix(".csv"))
        assert [row["id"] for row in rows] == sorted(collection)


def test_csv_tables_have_headers_when_empty():
    for page in CsvExporter().export(EpistemicGraph()):
        assert page.content.startswith("id,") and page.content.count("\n") == 1


def test_csv_values():
    client = ep.connect(graph=EpistemicGraph(), raise_on_error=True)
    client.register_assumption("A-2", "b")
    client.register_assumption("A-1", 'a "quoted", text\nin two lines')
    client.register_hypothesis("H-1", "h", assumptions=["A-2", "A-1"])
    client.register_observation("O-1", "zero", 0, "2026-01-02")
    client.register_observation("O-2", "structured", {"x": [1, None]}, "2026-01-02")
    client.register_observation("O-3", "a truth value", True, "2026-01-02")
    exported = tables(client.gateway.graph)
    assert exported["assumptions.csv"][0]["statement"] == 'a "quoted", text\nin two lines'
    hypothesis, = exported["hypotheses.csv"]
    assert hypothesis["assumptions"] == "A-1; A-2"
    assert hypothesis["notes"] == ""
    zero, structured, truth = (row["value"] for row in exported["observations.csv"])
    assert (zero, truth) == ("0", "true")
    assert json.loads(structured) == {"x": [1, None]}


def test_json_export_can_be_loaded_as_a_project(base_graph, tmp_path):
    base_graph.version = 7
    sink = DirectorySink(tmp_path)
    export(base_graph, JsonExporter(), sink)
    assert sink.written == [tmp_path / "graph.json"]
    loaded = JsonRepository(tmp_path / "graph.json").load()
    assert loaded.version == 7
    assert loaded.hypotheses == base_graph.hypotheses
    assert loaded.observations == base_graph.observations
    assert loaded.analyses == base_graph.analyses


@pytest.mark.parametrize("name", ["../out.csv", "a/b.csv", "/tmp/x.csv", ""])
def test_files_stay_inside_the_folder(tmp_path, name):
    with pytest.raises((ValueError, OSError)):
        DirectorySink(tmp_path / "out").emit([Artifact(name, "x")])
    assert [path.name for path in tmp_path.rglob("*")] == ["out"]


def test_artifacts_are_written_as_they_are_produced(tmp_path):
    def produce():
        yield Artifact("a", b"\x00")
        assert (tmp_path / "a").read_bytes() == b"\x00"
        yield Artifact("b", "ü")

    DirectorySink(tmp_path).emit(produce())
    assert (tmp_path / "b").read_text(encoding="utf-8") == "ü"
