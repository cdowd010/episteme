"""Results are noted along with the version of the script that gave them."""
from __future__ import annotations

import pytest

import episteme as ep
from episteme.adapters import ProjectFiles
from episteme.controlplane.factory import build_gateway
from episteme.epistemic.graph import EpistemicGraph
from episteme.epistemic.types import Severity


class Held(dict):
    """Files as a mapping from path to version."""

    version_of = dict.get


@pytest.fixture
def files():
    return Held({"fit.py": "sha256:one"})


@pytest.fixture
def gw(files):
    gateway = build_gateway(EpistemicGraph(), files=files)
    for identifier, path in (("AN-1", "fit.py"), ("AN-2", "project/fit.py"), ("AN-3", None)):
        assert gateway.register("analysis", {"id": identifier, "path": path}).status == "ok"
    return gateway


def about(gateway, identifier):
    return [f for f in gateway.validate() if f.source == f"analyses/{identifier}"]


def test_a_result_takes_the_version_its_script_has(gw):
    result = gw.record_run("AN-1", 1, {"id": "O-1", "description": "d"})
    assert gw.graph.analyses["AN-1"].last_result_sha == "sha256:one"
    assert gw.graph.observations["O-1"].source == "analysis:AN-1@sha256:one"
    assert gw.record_analysis_result("AN-1", 2).data["resource"]["last_result_sha"] == "sha256:one"
    assert "no file" not in result.message


def test_a_version_that_is_given_stays(gw):
    gw.record_analysis_result("AN-1", 2, git_sha="abc123")
    assert gw.graph.analyses["AN-1"].last_result_sha == "abc123" and not about(gw, "AN-1")


def test_a_path_without_a_file_is_pointed_out_when_the_result_comes_in(gw):
    result = gw.record_run("AN-2", 1, {"description": "d"})
    assert result.status == "ok" and "there is no file at 'project/fit.py'" in result.message
    assert "seen from the folder that holds episteme.toml" in result.message
    assert "no file" in gw.record_analysis_result("AN-2", 2).message
    assert "no file" not in gw.record_run("AN-3", 1, {"description": "e"}).message


def test_the_next_run_has_its_version_once_the_path_is_right(gw):
    gw.record_run("AN-2", 1, {"description": "d"})
    assert about(gw, "AN-2")
    gw.set("analysis", "AN-2", {"path": "fit.py"})
    gw.record_run("AN-2", 2, {"description": "e"})
    assert gw.graph.analyses["AN-2"].last_result_sha == "sha256:one" and not about(gw, "AN-2")


def test_a_script_that_changed_since_it_gave_the_result_is_flagged(gw, files):
    gw.record_analysis_result("AN-1", 1)
    assert not about(gw, "AN-1")
    files["fit.py"] = "sha256:two"
    [finding] = about(gw, "AN-1")
    assert finding.severity == Severity.WARNING and "sha256:one then, sha256:two now" in finding.message
    gw.record_analysis_result("AN-1", 1)
    assert not about(gw, "AN-1")
    del files["fit.py"]
    [finding] = about(gw, "AN-1")
    assert finding.severity == Severity.INFO and "no longer there" in finding.message


def test_a_changed_script_can_be_accepted_until_it_changes_again(gw, files):
    gw.record_analysis_result("AN-1", 1)
    files["fit.py"] = "sha256:two"
    [finding] = about(gw, "AN-1")
    assert gw.accept(finding.code, "only a comment").status == "ok"
    [finding] = about(gw, "AN-1")
    assert finding.accepted == "only a comment"
    files["fit.py"] = "sha256:three"
    [finding] = about(gw, "AN-1")
    assert finding.accepted is None


def test_without_the_files_nothing_is_said_about_them():
    gateway = build_gateway(EpistemicGraph())
    gateway.register("analysis", {"id": "AN-1", "path": "fit.py"})
    assert "no file" not in gateway.record_analysis_result("AN-1", 1).message


def test_every_interface_finds_the_scripts_from_the_projects_folder(tmp_path):
    (tmp_path / "episteme.toml").write_text('[episteme]\nproject_dir = "project"\n')
    (tmp_path / "fit.py").write_text("print(1)")
    client = ep.connect(workspace=tmp_path)
    client.register_analysis("AN-1", path="fit.py")
    client.record_analysis_result("AN-1", 1)
    assert not [f for f in client.validate() if f.source == "analyses/AN-1"]
    (tmp_path / "fit.py").write_text("print(2)")
    assert [f for f in client.validate() if "has changed since" in f.message]


def test_only_files_in_the_project_have_a_version(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "a.py").write_text("a")
    (tmp_path / "outside.py").write_text("b")
    files = ProjectFiles(project)
    assert files.version_of("a.py").startswith("sha256:")
    assert files.version_of("a.py") == files.version_of("./a.py")
    for path in ("../outside.py", str(tmp_path / "outside.py"), "missing.py", "."):
        assert files.version_of(path) is None
