"""Managed blocks in documents someone wrote by hand."""
from __future__ import annotations

import os

import pytest

from episteme.adapters import MarkdownProseSync
from episteme.controlplane.prose import sync_prose, verify_prose_sync
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.types import Severity

GRAPH = EpistemicGraph()


def render(graph, name):
    if name.startswith("bad"):
        raise ValueError(f"no {name}")
    return f"content of {name}"


@pytest.fixture
def document(tmp_path):
    """Write a document and return a syncer for it, and its path."""
    def write(text, name="notes.md"):
        path = tmp_path / name
        path.write_bytes(text.encode("utf-8"))
        return MarkdownProseSync([path], render, root=tmp_path), path
    return write


def block(name, content="old\n"):
    return f"<!-- episteme: {name} -->\n{content}<!-- /episteme -->\n"


def test_only_the_block_is_changed(document):
    before, after = "# Mine\n\n  odd   spacing \n", "\ntext without a newline at the end"
    syncer, path = document(before + block("a") + after)
    assert sync_prose(GRAPH, syncer) == {"notes.md:4 a": True}
    assert path.read_text() == before + block("a", "\ncontent of a\n\n") + after


def test_a_second_run_changes_nothing(document):
    syncer, path = document(block("a") + "between\n" + block("b", ""))
    sync_prose(GRAPH, syncer)
    before = path.stat()
    assert set(sync_prose(GRAPH, syncer).values()) == {False}
    assert verify_prose_sync(GRAPH, syncer) == []
    after = path.stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)


def test_dry_run_reports_without_writing(document):
    text = block("a")
    syncer, path = document(text)
    assert sync_prose(GRAPH, syncer, dry_run=True) == {"notes.md:1 a": True}
    assert path.read_text() == text


def test_windows_line_endings_are_kept(document):
    syncer, path = document(("Title\n" + block("a")).replace("\n", "\r\n"))
    sync_prose(GRAPH, syncer)
    content = path.read_bytes()
    assert content.count(b"\n") == content.count(b"\r\n") == 6
    assert verify_prose_sync(GRAPH, syncer) == []


@pytest.mark.parametrize("fence", ["```", "~~~", "````"])
def test_marks_in_a_code_fence_are_an_example(document, fence):
    text = f"{fence}\n```inner\n{block('bad')}{fence}\n" if fence != "```" else (
        f"{fence}\n{block('bad')}{fence}\n"
    )
    syncer, path = document(text + block("a"))
    assert list(sync_prose(GRAPH, syncer).values()) == [True]
    assert path.read_text().startswith(text)


@pytest.mark.parametrize("text, problem", [
    (block("bad"), "notes.md:1: Cannot fill the block: no bad"),
    ("\n<!-- episteme: a -->\n", "notes.md:2: Block has no"),
    ("<!-- episteme: a -->\n" + block("b"), "notes.md:1: Block has no"),
])
def test_a_problem_in_one_document_leaves_all_unchanged(tmp_path, text, problem):
    good, bad = tmp_path / "good.md", tmp_path / "notes.md"
    good.write_text(block("a"))
    bad.write_text(text)
    syncer = MarkdownProseSync([good, bad], render, root=tmp_path)
    with pytest.raises(ValueError, match=problem):
        sync_prose(GRAPH, syncer)
    assert (good.read_text(), bad.read_text()) == (block("a"), text)
    findings = verify_prose_sync(GRAPH, syncer)
    assert findings[0].source == "good.md:1"
    assert problem in f"{findings[1].source}: {findings[1].message}"
    assert {finding.severity for finding in findings} == {Severity.WARNING}


def test_all_problems_are_named_at_once(document):
    syncer, _ = document(block("bad 1") + block("bad 2"))
    with pytest.raises(ValueError, match="(?s)bad 1.*bad 2"):
        sync_prose(GRAPH, syncer)


def test_a_file_that_is_not_text_is_named(document):
    syncer, path = document("")
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="notes.md is not UTF-8"):
        sync_prose(GRAPH, syncer)


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links and file modes")
def test_links_and_permissions_survive(document, tmp_path):
    _, path = document(block("a"))
    path.chmod(0o640)
    link = tmp_path / "link.md"
    link.symlink_to(path)
    sync_prose(GRAPH, MarkdownProseSync([link], render, root=tmp_path))
    assert link.is_symlink()
    assert "content of a" in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o640
    assert sorted(p.name for p in tmp_path.iterdir()) == ["link.md", "notes.md"]
