"""Tests for the snapshot store."""
from __future__ import annotations

import pytest

from episteme.adapters import JsonSnapshotStore
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.model import Parameter


def test_round_trip_and_listing(tmp_path):
    store = JsonSnapshotStore(tmp_path / "snapshots")
    assert store.labels() == []
    graph = EpistemicGraph(version=4).register_parameter(Parameter("PAR-1", "n", 1))
    store.save("phase-1", graph)
    store.save("v1.2", EpistemicGraph())
    assert store.load("phase-1") == graph
    assert store.labels() == ["phase-1", "v1.2"]


def test_existing_snapshot_is_not_overwritten_by_accident(tmp_path):
    store = JsonSnapshotStore(tmp_path)
    store.save("a", EpistemicGraph())
    with pytest.raises(FileExistsError):
        store.save("a", EpistemicGraph(version=2))
    store.save("a", EpistemicGraph(version=2), overwrite=True)
    assert store.load("a").version == 2


def test_missing_snapshot_names_the_ones_that_exist(tmp_path):
    store = JsonSnapshotStore(tmp_path)
    store.save("a", EpistemicGraph())
    with pytest.raises(FileNotFoundError, match="there are: a"):
        store.load("b")


@pytest.mark.parametrize("label", ["", "../graph", "a/b", ".hidden", "a b"])
def test_label_cannot_escape_the_directory(tmp_path, label):
    with pytest.raises(ValueError):
        JsonSnapshotStore(tmp_path / "s").save(label, EpistemicGraph())
