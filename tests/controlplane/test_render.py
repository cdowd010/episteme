"""Writing pages, and leaving alone what is up to date."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.controlplane import render
from episteme.controlplane.render import compute_fingerprint, render_all
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.ports import Artifact


class Counting:
    """Renders two pages, and counts how often it was asked to."""

    def __init__(self):
        self.calls = 0

    def render(self, graph):
        self.calls += 1
        yield Artifact("ids.md", " ".join(sorted(graph.hypotheses)))
        yield Artifact("fixed.md", "always the same")


@pytest.fixture
def client():
    client = ep.connect(graph=EpistemicGraph(), raise_on_error=True)
    client.register_hypothesis("H-1", "h")
    return client


@pytest.fixture
def run(client, tmp_path):
    """Render the client's graph as it is now."""
    renderer = Counting()

    def run(output="views", cache_path=tmp_path / "cache" / "render.json", **kwargs):
        return render_all(
            client.gateway.graph, renderer, tmp_path / output, cache_path=cache_path, **kwargs
        )

    run.renderer = renderer
    return run


def test_nothing_is_rendered_twice(run, tmp_path):
    assert run() == {"ids.md": True, "fixed.md": True}
    assert (tmp_path / "views" / "ids.md").read_text() == "H-1"
    assert run() == {"ids.md": False, "fixed.md": False}
    assert run.renderer.calls == 1


def test_only_pages_that_differ_are_written(run, client, tmp_path):
    run()
    client.register_hypothesis("H-2", "h")
    assert run() == {"ids.md": True, "fixed.md": False}
    assert (tmp_path / "views" / "ids.md").read_text() == "H-1 H-2"


def test_edited_and_deleted_pages_are_restored(run, tmp_path):
    run()
    (tmp_path / "views" / "ids.md").write_text("edited")
    assert run() == {"ids.md": True, "fixed.md": False}
    (tmp_path / "views" / "fixed.md").unlink()
    assert run() == {"ids.md": False, "fixed.md": True}
    assert (tmp_path / "views" / "ids.md").read_text() == "H-1"


def test_the_cache_does_not_vouch_for_another_folder(run):
    run()
    assert run(output="elsewhere") == {"ids.md": True, "fixed.md": True}


def test_a_new_version_renders_again(run, monkeypatch):
    run()
    monkeypatch.setattr(render, "__version__", "99")
    run()
    assert run.renderer.calls == 2


def test_force_writes_everything(run):
    run()
    assert run(force=True) == {"ids.md": True, "fixed.md": True}


@pytest.mark.parametrize("content", ["{", '["ids.md"]', '{"ids.md": 3}', '{"gone.md": "x"}', "\udcff"])
def test_a_damaged_cache_only_costs_time(run, tmp_path, content):
    run()
    (tmp_path / "cache" / "render.json").write_bytes(content.encode("utf-8", "surrogateescape"))
    assert run() == {"ids.md": False, "fixed.md": False}
    assert run.renderer.calls == 2


def test_works_without_a_cache(run):
    run(cache_path=None)
    assert run(cache_path=None) == {"ids.md": False, "fixed.md": False}


def test_fingerprint_follows_content_only():
    def graph(*ids):
        client = ep.connect(graph=EpistemicGraph(), raise_on_error=True)
        for identifier in ids:
            client.register_hypothesis(identifier, "h")
        return client

    one, other = graph("H-1", "H-2"), graph("H-2", "H-1")
    before = compute_fingerprint(one.gateway.graph)
    assert before == compute_fingerprint(other.gateway.graph)
    other.set_hypothesis("H-1", notes="n")
    assert before != compute_fingerprint(other.gateway.graph)
