"""The ``episteme`` command."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

pytest.importorskip("click")
pytest.importorskip("rich")

from click.testing import CliRunner

import episteme as ep
from episteme.interfaces.cli.app import cli


def run(*args, workspace=None):
    where = ["--workspace", str(workspace)] if workspace else []
    return CliRunner(env={"COLUMNS": "200"}).invoke(cli, [*args, *where])


def files(workspace):
    return {p: p.read_bytes() for p in workspace.rglob("*") if p.is_file()}


@pytest.fixture
def workspace(tmp_path):
    with ep.connect(workspace=tmp_path, raise_on_error=True) as client:
        client.register_assumption("A-1", "holds", type="empirical")
        client.register_hypothesis("H-1", "h", category="quantitative", assumptions=["A-1"])
    return tmp_path


@pytest.fixture
def critical(workspace):
    with ep.connect(workspace=workspace, raise_on_error=True) as client:
        client.transition_assumption("A-1", "falsified")
    return workspace


READS = [("health",), ("validate",), ("status",), ("snapshot", "list")]


@pytest.mark.parametrize("command", READS)
def test_reads_leave_the_workspace_alone(workspace, command):
    before = files(workspace)
    assert run(*command, workspace=workspace).exit_code == 0
    assert files(workspace) == before


@pytest.mark.parametrize("command", [*READS, ("snapshot", "save", "a"), ("snapshot", "load", "a")])
def test_every_command_prints_json(workspace, command):
    ep.connect(workspace=workspace).save_snapshot("a", overwrite=True)
    result = run(*command, "--json", *(["--overwrite"] if "save" in command else []), workspace=workspace)
    assert result.exit_code == 0, result.output
    assert isinstance(json.loads(result.stdout), dict)


def test_health_counts_and_validate_lists(workspace):
    report = json.loads(run("health", "--json", workspace=workspace).stdout)
    assert report["overall"] == "WARNINGS"
    assert report["critical"] == 0
    assert report["warning"] == sum(f["severity"] == "WARNING" for f in report["findings"])
    listed = run("validate", workspace=workspace).output
    assert all(f["message"] in listed for f in report["findings"])


@pytest.mark.parametrize("command", ["health", "validate"])
@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_critical_findings_give_exit_code_1(critical, command, flags):
    result = run(command, *flags, workspace=critical)
    assert result.exit_code == 1
    assert "A-1" in result.output


def test_status_reports_but_does_not_judge(critical):
    result = run("status", workspace=critical)
    assert result.exit_code == 0
    assert "CRITICAL" in result.output


def test_status_shows_counts_and_gaps(workspace):
    text = run("status", workspace=workspace).output
    assert "Quantitative hypotheses without a prediction: H-1" in text
    assert "Empirical assumptions without a falsifiable consequence: A-1" in text
    metrics = json.loads(run("status", "--json", workspace=workspace).stdout)["metrics"]
    assert (metrics["hypothesis_count"], metrics["assumption_count"]) == (1, 1)


def test_text_in_brackets_is_printed_as_it_is(workspace):
    """Rich reads ``[...]`` as markup, and drops it."""
    with ep.connect(workspace=workspace, raise_on_error=True) as client:
        client.register_parameter("PAR[bold]1", "n", 1)
        client.register_analysis("AN[red]1", uses_parameters=["PAR[bold]1"])
        client.record_analysis_result("AN[red]1", 1)
        client.set_parameter("PAR[bold]1", value=2)
    text = run("validate", workspace=workspace).output
    assert "analyses/AN[red]1" in text and "['PAR[bold]1']" in text


def test_tampering_with_the_log_is_reported(workspace):
    log = workspace / "project" / "data" / "transactions.jsonl"
    log.write_text(log.read_text().replace("A-1", "A-2"))
    result = run("validate", workspace=workspace)
    assert result.exit_code == 1
    assert "transactions.jsonl:1" in result.output


# ── When it cannot run ────────────────────────────────────────────


@pytest.mark.parametrize("command", [
    *READS, ("snapshot", "save", "a"), ("render",), ("export", "out"), ("prose",),
])
def test_a_folder_without_a_project_is_not_healthy(tmp_path, command):
    result = run(*command, workspace=tmp_path)
    assert result.exit_code == 2
    assert "--workspace" in result.output
    assert list(tmp_path.iterdir()) == []


def test_unreadable_files_are_named(workspace):
    graph = workspace / "project" / "data" / "graph.json"
    graph.write_text("{")
    result = run("status", workspace=workspace)
    assert result.exit_code == 2 and str(graph) in result.output

    (workspace / "episteme.toml").write_text("x = [")
    result = run("status", workspace=workspace)
    assert result.exit_code == 2 and "episteme.toml" in result.output


# ── Snapshots ─────────────────────────────────────────────────────


def test_going_back_to_a_snapshot_and_undoing_it(workspace):
    def hypotheses():
        return [h.id for h in ep.connect(workspace=workspace).list_hypotheses().data]

    assert run("snapshot", "save", "phase-1", workspace=workspace).exit_code == 0
    with ep.connect(workspace=workspace) as client:
        client.register_hypothesis("H-2", "later")
    backup = json.loads(
        run("snapshot", "load", "phase-1", "--json", workspace=workspace).stdout
    )["backup"]
    assert hypotheses() == ["H-1"]
    assert run("snapshot", "load", backup, workspace=workspace).exit_code == 0
    assert hypotheses() == ["H-1", "H-2"]


def test_snapshot_mistakes(workspace):
    assert run("snapshot", "save", "a", workspace=workspace).exit_code == 0
    assert run("snapshot", "save", "a", workspace=workspace).exit_code == 2
    assert run("snapshot", "save", "a", "--overwrite", workspace=workspace).exit_code == 0
    assert run("snapshot", "save", "../a", workspace=workspace).exit_code == 2
    result = run("snapshot", "load", "b", workspace=workspace)
    assert result.exit_code == 2 and "there are: a" in result.output


# ── Documents ─────────────────────────────────────────────────────


@pytest.fixture
def notes(workspace):
    """A document of the user's own, with one managed block."""
    (workspace / "episteme.toml").write_text('[episteme]\nprose = ["notes.md"]\n')
    path = workspace / "notes.md"
    path.write_text("Mine\n\n<!-- episteme: assumptions -->\n<!-- /episteme -->\n")
    return path


def test_render_writes_pages_once(workspace):
    first = json.loads(run("render", "--json", workspace=workspace).stdout)
    assert "summary.md" in first["changed"] and first["unchanged"] == []
    assert "H-1" in (workspace / "project" / "views" / "hypotheses.md").read_text()
    assert "up to date" in run("render", workspace=workspace).output
    assert "Wrote summary.md" in run("render", "--force", workspace=workspace).output


def test_render_to_a_chosen_folder(workspace, tmp_path):
    assert run("render", "-o", str(tmp_path / "out"), workspace=workspace).exit_code == 0
    assert (tmp_path / "out" / "summary.md").exists()
    assert not (workspace / "project" / "views").exists()


@pytest.mark.parametrize("flags, expected", [([], 12), (["--format", "json"], 1)])
def test_export_names_its_files(workspace, tmp_path, flags, expected):
    result = run("export", str(tmp_path / "out"), *flags, "--json", workspace=workspace)
    listed = json.loads(result.stdout)["files"]
    assert len(listed) == expected
    assert sorted(listed) == sorted(str(path) for path in (tmp_path / "out").iterdir())


def test_prose_check_fails_until_the_document_is_updated(workspace, notes):
    before = notes.read_text()
    result = run("prose", "--check", workspace=workspace)
    assert result.exit_code == 1 and "notes.md:3" in result.output
    findings = json.loads(run("prose", "--check", "--json", workspace=workspace).stdout)["findings"]
    assert [f["source"] for f in findings] == ["notes.md:3"]
    assert notes.read_text() == before

    assert "Updated notes.md:3 assumptions" in run("prose", workspace=workspace).output
    assert notes.read_text().startswith("Mine\n") and "A-1" in notes.read_text()
    assert run("prose", "--check", workspace=workspace).exit_code == 0


def test_prose_mistakes(workspace, notes):
    notes.write_text("<!-- episteme: hypothesis H-9 -->\n<!-- /episteme -->\n")
    result = run("prose", workspace=workspace)
    assert result.exit_code == 2 and "H-9" in result.output
    notes.unlink()
    result = run("prose", workspace=workspace)
    assert result.exit_code == 2 and "notes.md" in result.output
    (workspace / "episteme.toml").unlink()
    result = run("prose", workspace=workspace)
    assert result.exit_code == 2 and "episteme.toml" in result.output


@pytest.mark.parametrize("command", [("render",), ("export", "out"), ("prose",)])
def test_documents_do_not_change_the_record(workspace, notes, command, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    data = workspace / "project" / "data"
    before = files(data)
    assert run(*command, workspace=workspace).exit_code == 0
    assert files(data) == before


# ── Starting it ───────────────────────────────────────────────────


def test_runs_as_a_module(workspace):
    done = subprocess.run(
        [sys.executable, "-m", "episteme", "health", "-w", str(workspace)],
        capture_output=True, text=True,
    )
    assert done.returncode == 0 and "WARNINGS" in done.stdout


def test_errors_leave_standard_output_empty(tmp_path):
    """So that a script reading JSON from it does not get something else."""
    done = subprocess.run(
        [sys.executable, "-m", "episteme", "status", "--json", "-w", str(tmp_path)],
        capture_output=True, text=True,
    )
    assert done.returncode == 2
    assert done.stdout == "" and "--workspace" in done.stderr


@pytest.mark.parametrize("module, options, missing, extra", [
    ("episteme.interfaces.cli", [], "click", "episteme[cli]"),
    ("episteme.interfaces.cli", [], "rich", "episteme[cli]"),
    ("episteme.interfaces.mcp", ["--read-only"], "mcp", "episteme[mcp]"),
])
def test_missing_extras_say_what_to_install(module, options, missing, extra):
    code = (
        f"import sys; sys.modules[{missing!r}] = None; sys.argv = {['x', *options]}\n"
        f"import episteme\nfrom {module} import main; main()"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 1
    assert extra in done.stderr and "Traceback" not in done.stderr
    assert "git+https" in done.stderr   # the name on PyPI belongs to someone else
