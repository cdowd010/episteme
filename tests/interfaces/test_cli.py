"""The ``episteme`` command."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip("click")
pytest.importorskip("rich")

from click.testing import CliRunner

import episteme as ep
from episteme.epistemic.codec import ENTITY_TYPES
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


READS = [
    ("health",), ("validate",), ("status",), ("snapshot", "list"), ("log",),
    ("list", "hypotheses"), ("search", "h"), ("show", "H-1"),
]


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


def test_status_counts_and_gaps(workspace):
    text = run("status", "--counts", workspace=workspace).output
    assert "Quantitative hypotheses without a prediction: H-1" in text
    assert "Empirical assumptions without a falsifiable consequence: A-1" in text
    metrics = json.loads(run("status", "--counts", "--json", workspace=workspace).stdout)["metrics"]
    assert (metrics["hypothesis_count"], metrics["assumption_count"]) == (1, 1)


def test_status_says_where_the_project_stands(verdicts):
    with ep.connect(workspace=verdicts, agent_id="ana", raise_on_error=True) as ana:
        ana.register_prediction("P-3", "ECE on CIFAR-100", "0.04 ± 0.01", hypothesis_ids=["H-1"])
        ana.register_dead_end("DE-1", "Mixup", "Made it worse")
    text = run("status", workspace=verdicts).output
    for expected in (
        "1 hypothesis; 3 predictions: 2 confirmed, 1 pending; 2 verdicts await review.",
        "Hypotheses", "H-1", "2 confirmed", "Awaiting evidence", "ECE on CIFAR-100: 0.04 ± 0.01",
        "Awaiting review", "confirmed by ana", "Dead ends", "Mixup", "Recent changes",
        "register dead end", "'episteme review' goes through",
    ):
        assert expected in text
    assert "Aims" not in text and "Awaiting a verdict" not in text
    data = json.loads(run("status", "--json", workspace=verdicts).stdout)
    assert [line["id"] for line in data["awaiting_review"]] == ["P-1", "P-2"]
    assert "aims" not in data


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


@pytest.mark.parametrize("flags, expected", [([], len(ENTITY_TYPES)), (["--format", "json"], 1)])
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


# ── History ───────────────────────────────────────────────────────


def graph_file(workspace):
    return workspace / "project" / "data" / "graph.json"


def test_log_shows_old_and_new_values(workspace):
    with ep.connect(workspace=workspace, agent_id="ada") as client:
        client.set_hypothesis("H-1", statement="better", notes="n")
    shown = run("log", "H-1", workspace=workspace).output
    assert "update hypothesis H-1 by ada" in shown
    assert "statement: h → better" in shown and "notes: n" in shown
    assert "A-1" not in run("log", "--by", "ada", workspace=workspace).output
    assert "1 earlier change(s)" in run("log", "H-1", "-n", "1", workspace=workspace).output
    assert "Nothing on record" in run("log", "--since", "2999-01-01", workspace=workspace).output
    assert run("log", "H-404", workspace=workspace).exit_code == 2


def test_reconcile_accepts_or_undoes_outside_changes(workspace):
    def doctor():
        text = graph_file(workspace).read_text()
        graph_file(workspace).write_text(text.replace('"statement": "h"', '"statement": "x"'))

    doctor()
    assert run("validate", workspace=workspace).exit_code == 1
    assert run("reconcile", "--keep", "graph", workspace=workspace).exit_code == 2   # no reason
    assert "Undid" in run("reconcile", "--keep", "log", workspace=workspace).output
    assert ep.connect(workspace=workspace).get_hypothesis("H-1").data.statement == "h"

    doctor()
    accepted = CliRunner(env={"EPISTEME_AGENT_ID": "ada"}).invoke(
        cli, ["reconcile", "--keep", "graph", "--reason", "typo", "-w", str(workspace)])
    assert "Accepted" in accepted.output
    shown = run("log", "H-1", workspace=workspace).output
    assert "by ada" in shown and "reason: typo" in shown and "h → x" in shown
    assert "already agree" in run("reconcile", "--keep", "log", workspace=workspace).output
    assert run("validate", workspace=workspace).exit_code == 0


def test_merge_asks_reports_and_exits_accordingly(workspace):
    log = workspace / "project" / "data" / "transactions.jsonl"
    common, stored, sides = log.read_text(), graph_file(workspace).read_text(), []
    for name in ("first", "second"):
        log.write_text(common)
        graph_file(workspace).write_text(stored)
        with ep.connect(workspace=workspace, raise_on_error=True) as client:
            client.set_hypothesis("H-1", statement=name)
            client.register_hypothesis("H-2", name)
        sides.append(log.read_text().removeprefix(common))
    log.write_text(f"{common}<<<<<<< HEAD\n{sides[0]}=======\n{sides[1]}>>>>>>> other\n")

    undecided = run("merge", workspace=workspace)
    assert undecided.exit_code == 1
    assert "hypothesis H-1, statement" in undecided.output
    assert "ours:   first" in undecided.output and "theirs: second" in undecided.output
    merged = run("merge", "--prefer", "theirs", "--by", "ada", workspace=workspace)
    assert merged.exit_code == 0 and "theirs is now H-2-2" in merged.output
    assert run("merge", workspace=workspace).exit_code == 2     # nothing left to merge
    assert "merge graph by ada" in run("log", workspace=workspace).output
    assert run("validate", workspace=workspace).exit_code == 0


def test_errors_leave_standard_output_empty(tmp_path):
    """So that a script reading JSON from it does not get something else."""
    done = subprocess.run(
        [sys.executable, "-m", "episteme", "status", "--json", "-w", str(tmp_path)],
        capture_output=True, text=True,
    )
    assert done.returncode == 2
    assert done.stdout == "" and "--workspace" in done.stderr


@pytest.mark.parametrize("module, options, missing, extra", [
    ("episteme.interfaces.cli", [], "click", "episteme-research[cli]"),
    ("episteme.interfaces.cli", [], "rich", "episteme-research[cli]"),
    ("episteme.interfaces.mcp", ["--read-only"], "mcp", "episteme-research[mcp]"),
])
def test_missing_extras_say_what_to_install(module, options, missing, extra):
    code = (
        f"import sys; sys.modules[{missing!r}] = None; sys.argv = {['x', *options]}\n"
        f"import episteme\nfrom {module} import main; main()"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 1
    assert extra in done.stderr and "Traceback" not in done.stderr


# ── Setting up ────────────────────────────────────────────────────


def test_init_sets_up_a_project_that_works(tmp_path):
    folder = tmp_path / "new"
    result = run("init", str(folder))
    assert result.exit_code == 0 and "Created episteme.toml" in result.output
    assert run("health", workspace=folder).exit_code == 0
    with ep.connect(workspace=folder) as client:
        client.register_hypothesis(None, "h")
    before = files(folder)
    assert "already" in run("init", str(folder)).output
    assert files(folder) == before


def test_init_works_with_a_record_kept_elsewhere(tmp_path):
    folder, record = tmp_path / "project", tmp_path / "record"
    folder.mkdir()
    (folder / "episteme.toml").write_text(f"[episteme]\nproject_dir = {json.dumps(str(record))}\n")
    result = run("init", str(folder))
    assert result.exit_code == 0 and str(record) in result.output.replace("\n", "")
    assert (record / "data").is_dir()


def test_init_keeps_the_settings_there_are(tmp_path):
    settings = tmp_path / "episteme.toml"
    settings.write_text('[episteme]\nproject_dir = "record"\n')
    run("init", str(tmp_path))
    assert settings.read_text() == '[episteme]\nproject_dir = "record"\n'
    assert (tmp_path / "record" / "data").is_dir() and not (tmp_path / "project").exists()


@pytest.mark.parametrize("uvx, command, args", [
    ("/usr/bin/uvx", "uvx", ["--from", "episteme-research[mcp,postgres]", "episteme-mcp", "--agent-id", "claude"]),
    (None, "episteme-mcp", ["--agent-id", "claude"]),
])
def test_init_sets_up_claude_code(tmp_path, monkeypatch, uvx, command, args):
    from episteme.interfaces.cli import setting_up
    monkeypatch.setattr(setting_up.shutil, "which", lambda name, path=None: uvx if name == "uvx" else None)
    result = run("init", str(tmp_path), "--claude")
    assert result.exit_code == 0 and "Created .mcp.json" in result.output
    assert "Claude Code will ask" in result.output
    config = json.loads((tmp_path / ".mcp.json").read_text())
    assert config == {"mcpServers": {"episteme": {"command": command, "args": args}}}


def test_what_only_this_environment_has_is_started_by_its_full_path(tmp_path, monkeypatch):
    """Claude Code is not started in the environment that is active here."""
    from episteme.interfaces.cli import setting_up
    here, elsewhere = tmp_path / "venv" / "bin", tmp_path / "usr" / "bin"
    for folder in (here, elsewhere):
        folder.mkdir(parents=True)
        suffix = ".exe" if sys.platform == "win32" else ""
        (folder / f"episteme-mcp{suffix}").write_text("")
        (folder / f"episteme-mcp{suffix}").chmod(0o755)
    monkeypatch.setattr(setting_up.sys, "executable", str(here / "python"))

    monkeypatch.setenv("PATH", str(here))
    result = run("init", str(tmp_path / "a"), "--claude")
    server = json.loads((tmp_path / "a" / ".mcp.json").read_text())["mcpServers"]["episteme"]
    assert Path(server["command"]).parent == here
    assert "full path" in result.output

    monkeypatch.setenv("PATH", os.pathsep.join([str(here), str(elsewhere)]))
    result = run("init", str(tmp_path / "b"), "--claude")
    server = json.loads((tmp_path / "b" / ".mcp.json").read_text())["mcpServers"]["episteme"]
    assert server["command"] == "episteme-mcp" and "full path" not in result.output


def test_init_says_what_comes_next(tmp_path):
    assert "Next: write down a first hypothesis" in run("init", str(tmp_path)).output
    assert "Next" not in run("init", str(tmp_path)).output


def test_init_adds_to_the_servers_claude_code_has_and_leaves_its_own(tmp_path):
    path = tmp_path / ".mcp.json"
    path.write_text('{"mcpServers": {"other": {"command": "x"}}, "keep": 1}')
    assert run("init", str(tmp_path), "--claude").exit_code == 0
    config = json.loads(path.read_text())
    assert set(config["mcpServers"]) == {"other", "episteme"} and config["keep"] == 1
    config["mcpServers"]["episteme"]["args"].append("--read-only")
    path.write_text(json.dumps(config))
    before = path.read_text()
    assert "already" in run("init", str(tmp_path), "--claude").output
    assert path.read_text() == before


@pytest.mark.parametrize("text, says", [("{", "not valid JSON"), ('{"mcpServers": []}', "not a mapping")])
def test_init_leaves_a_claude_code_file_it_cannot_read(tmp_path, text, says):
    path = tmp_path / ".mcp.json"
    path.write_text(text)
    result = run("init", str(tmp_path), "--claude")
    assert result.exit_code == 2 and says in result.output
    assert path.read_text() == text


def test_a_folder_without_a_project_says_how_to_start_one(tmp_path):
    result = run("status", workspace=tmp_path)
    assert result.exit_code == 2 and "episteme init" in result.output


# ── Looking things up ─────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["hypothesis", "hypotheses", "Hypotheses"])
def test_list_takes_either_form(workspace, kind):
    assert "H-1" in run("list", kind, workspace=workspace).output


def test_list_by_status(workspace):
    with ep.connect(workspace=workspace) as client:
        client.register_dead_end("DE-1", "no luck", "d")
    assert "no luck" in run("list", "dead-ends", "--status", "active", workspace=workspace).output
    assert "Nothing" in run("list", "dead_ends", "--status", "archived", workspace=workspace).output
    assert run("list", "ideas", workspace=workspace).exit_code == 2


def test_lists_can_be_read_in_a_narrow_terminal(workspace):
    long = "P-the-share-of-cells-that-survive-a-night-in-the-cold"
    with ep.connect(workspace=workspace) as client:
        client.register_prediction(long, "share of cells that survive", "> 0.8")
    runner = CliRunner(env={"COLUMNS": "80"})
    shown = runner.invoke(cli, ["list", "predictions", "--workspace", str(workspace)]).output
    assert shown.splitlines()[-3].rstrip() == long          # with the text under it
    assert "share of cells that survive" in shown and "pending; predicted: > 0.8" in shown
    assert max(map(len, shown.splitlines())) <= 80


def test_show_has_fields_links_evidence_and_findings(workspace):
    with ep.connect(workspace=workspace, agent_id="ada") as client:
        client.register_prediction("P-1", "yield [sic]", 0.0, hypothesis_ids=["H-1"])
        client.register_observation("O-1", "30 runs", 0.0, "2026-01-01", predictions=["P-1"])
        client.set_prediction("P-1", status="confirmed", observed=0.0, adjudication_rationale={
            "text": "agrees", "evidence_refs": ["O-1"]})
    text = run("show", "H-1", workspace=workspace).output
    assert "A-1  holds" in text and "1 confirmed." in text
    assert "P-1  confirmed: yield [sic], predicted 0.0, observed 0.0" in text
    text = run("show", "P-1", workspace=workspace).output
    assert "agrees (by ada, citing O-1)" in text and "terms at evidence" not in text
    assert run("show", "X-9", workspace=workspace).exit_code == 2
    [item] = json.loads(run("show", "P-1", "--json", workspace=workspace).stdout)["items"]
    assert item["resource"] == "prediction" and item["findings"]


def test_show_covers_every_entity_with_the_id(workspace):
    with ep.connect(workspace=workspace) as client:
        client.register_parameter("H-1", "same name", 1)
    text = run("show", "H-1", workspace=workspace).output
    assert "hypothesis H-1" in text and "\n\nparameter H-1" in text


def test_show_tells_open_findings_from_accepted_ones(workspace):
    with ep.connect(workspace=workspace) as client:
        findings = client.validate()
    accepted = next(f for f in findings if f.source == "assumptions/A-1")
    elsewhere = next(f for f in findings if f.source == "hypotheses/H-1")
    assert accepted.message in (text := run("show", "A-1", workspace=workspace).output)
    assert "accepted:" not in text and elsewhere.message not in text
    run("accept", accepted.code, "--reason", "known", workspace=workspace)
    text = run("show", "A-1", workspace=workspace).output
    assert f"accepted: {accepted.message} (because: known)" in text
    assert text.count(accepted.message) == 1


def test_show_names_what_is_missing(workspace):
    path = workspace / "project" / "data" / "graph.json"
    graph = json.loads(path.read_text())
    graph["hypotheses"][0]["assumptions"].append("A-9")
    path.write_text(json.dumps(graph))
    assert "A-9  (missing)" in run("show", "H-1", workspace=workspace).output


def test_search(workspace):
    result = run("search", "HOLDS", workspace=workspace)
    assert "A-1" in result.output and "H-1" not in result.output
    with ep.connect(workspace=workspace) as client:
        client.register_dead_end("DE-1", "no status shown", description="cold")
        client.register_parameter("PAR-1", "temperature of the cold side", 1)
    text = run("search", "cold", workspace=workspace).output
    assert "DE-1" in text and "PAR-1" in text and "(empty)" not in text
    assert "Nothing found" in run("search", "holds", "not", workspace=workspace).output
    assert "Nothing found" in run("search", "holds", "--kind", "hypotheses", workspace=workspace).output


# ── Accepting findings ────────────────────────────────────────────


def test_a_finding_can_be_accepted_and_opened_again(workspace):
    before = json.loads(run("health", "--json", workspace=workspace).stdout)
    code = next(f["code"] for f in before["findings"] if f["severity"] == "WARNING")
    assert code in run("validate", workspace=workspace).output
    assert run("accept", code, workspace=workspace).exit_code == 2    # without a reason
    result = run("accept", code, "--reason", "known", "--by", "ada", workspace=workspace)
    assert result.exit_code == 0
    [accepted] = json.loads(run("list", "acceptances", "--json", workspace=workspace).stdout)["items"]
    after = run("validate", workspace=workspace).output
    assert code not in after and "1 more accepted" in after
    assert "known" in run("list", "acceptances", workspace=workspace).output
    assert "by ada" in run("log", accepted["id"], workspace=workspace).output
    assert run("accept", code, "--reason", "again", workspace=workspace).exit_code == 2
    assert run("reopen", accepted["id"], "--by", "eve", workspace=workspace).exit_code == 0
    assert "by eve" in run("log", accepted["id"], workspace=workspace).output
    assert code in run("validate", workspace=workspace).output


def test_a_critical_finding_cannot_be_accepted(critical):
    found = json.loads(run("validate", "--json", workspace=critical).stdout)["findings"]
    result = run("accept", found[0]["code"], "--reason", "no matter", workspace=critical)
    assert result.exit_code == 2 and "resolved, not accepted" in result.output


# ── Reviewing verdicts ────────────────────────────────────────────


@pytest.fixture
def verdicts(tmp_path):
    """P-1 and P-2, each confirmed by 'ana' on evidence only ana recorded."""
    with ep.connect(workspace=tmp_path, agent_id="ana", raise_on_error=True) as ana:
        ana.register_hypothesis("H-1", "Label smoothing improves calibration")
        ana.register_analysis("AN-1", path="train.py")
        for pid, claim, value in (("P-1", "< 0.03", 0.021), ("P-2", "> 0.9", 0.93)):
            ana.register_prediction(pid, "metric", claim, hypothesis_ids=["H-1"])
            _, obs = ana.record_run(
                "AN-1", value, description=f"{pid} over 3 seeds", predictions=[pid],
                git_sha="abc1234",
            ).data
            ana.set_prediction(pid, status="confirmed", observed=value, adjudication_rationale={
                "text": f"{pid} met", "evidence_refs": [obs.id],
            })
    return tmp_path


def reviews(workspace):
    return {r.prediction or r.hypothesis: r for r in ep.connect(workspace=workspace).list_reviews().data}


def test_review_lists_what_awaits_it_when_nobody_is_at_the_terminal(verdicts):
    before = files(verdicts)
    result = run("review", "--by", "ben", workspace=verdicts)
    assert result.exit_code == 0, result.output
    for expected in ("P-1  confirmed by ana", "metric: < 0.03", "meets the claim",
                     "P-1 met", "cited", "H-1  Label smoothing", "episteme review ID --agree"):
        assert expected in result.output
    assert files(verdicts) == before


def test_review_lists_verdicts_as_json_and_leaves_out_your_own(verdicts):
    listed = json.loads(run("review", "--by", "ben", "--json", workspace=verdicts).output)
    assert [item["id"] for item in listed["items"]] == ["P-1", "P-2"]
    assert listed["items"][0]["outcome"]["met"] is True
    assert json.loads(run("review", "--by", "ana", "--json", workspace=verdicts).output) == {"items": []}
    own = run("review", "--by", "ana", workspace=verdicts).output
    assert "2 verdict(s) you decided or recorded evidence for are left to someone else" in own


def test_review_records_agreement_for_several_at_once(verdicts):
    result = run("review", "P-1", "P-2", "--agree", "--by", "ben", workspace=verdicts)
    assert result.exit_code == 0, result.output
    assert "Agreed with P-1, P-2" in result.output
    assert {pid: (r.by, r.agrees) for pid, r in reviews(verdicts).items()} == {
        "P-1": ("ben", True), "P-2": ("ben", True),
    }
    assert "No verdict awaits your review" in run("review", "--by", "cy", workspace=verdicts).output
    assert "await review" not in run("validate", workspace=verdicts).output


@pytest.mark.parametrize("args, says", [
    (("P-1", "--by", "ben"), "Say --agree or --disagree"),
    (("P-1", "--disagree", "--by", "ben"), "Say why you disagree"),
    (("P-1", "--agree", "--by", "ana"), "a review has to come from someone else"),
])
def test_review_refuses_what_it_cannot_record(verdicts, args, says):
    before = files(verdicts)
    result = run("review", *args, workspace=verdicts)
    assert result.exit_code == 2 and says in result.output
    assert files(verdicts) == before


def test_review_asks_about_each_verdict_at_a_terminal(verdicts, monkeypatch):
    from episteme.interfaces.cli import reviewing
    monkeypatch.setattr(reviewing, "_interactive", lambda: True)
    result = CliRunner(env={"COLUMNS": "200"}).invoke(
        cli, ["review", "--by", "ben", "--workspace", str(verdicts)], input="y\n\nn\nOne seed\n",
    )
    assert result.exit_code == 0, result.output
    assert "1 of 2" in result.output and "2 of 2" in result.output
    assert "Agreed with P-1" in result.output
    assert "Objected to P-2" in result.output
    found = reviews(verdicts)
    assert (found["P-1"].agrees, found["P-1"].note) == (True, None)
    assert (found["P-2"].agrees, found["P-2"].note) == (False, "One seed")


def test_review_at_a_terminal_can_skip_and_stop(verdicts, monkeypatch):
    from episteme.interfaces.cli import reviewing
    monkeypatch.setattr(reviewing, "_interactive", lambda: True)
    before = files(verdicts)
    result = CliRunner().invoke(cli, ["review", "--by", "ben", "--workspace", str(verdicts)],
                                input="s\nq\n")
    assert result.exit_code == 0 and files(verdicts) == before


def test_review_takes_the_name_from_git_or_the_environment(verdicts, monkeypatch):
    from episteme.interfaces.cli import reviewing
    monkeypatch.setattr(reviewing, "git_name", lambda workspace: "gil")
    assert run("review", "P-1", "--agree", workspace=verdicts).exit_code == 0
    runner = CliRunner(env={"EPISTEME_AGENT_ID": "eve"})
    assert runner.invoke(cli, ["review", "P-2", "--agree", "--workspace", str(verdicts)]).exit_code == 0
    assert {pid: r.by for pid, r in reviews(verdicts).items()} == {"P-1": "gil", "P-2": "eve"}


def test_an_objection_is_answered_and_withdrawn(verdicts):
    result = run("review", "H-1", "P-1", "--disagree", "--note", "No control", "--by", "ben", workspace=verdicts)
    assert result.exit_code == 0 and "Objected to H-1, P-1" in result.output
    assert "ben objects (R-H-1): No control" in run("validate", workspace=verdicts).output
    result = run("review", "R-H-1", "--reply", "There is one", "--by", "ana", workspace=verdicts)
    assert result.exit_code == 0 and "Replied to R-H-1" in result.output
    assert (reviews(verdicts)["H-1"].reply, reviews(verdicts)["H-1"].replied_by) == ("There is one", "ana")
    result = run("review", "R-H-1", "R-P-1", "--withdraw", "--by", "ben", workspace=verdicts)
    assert result.exit_code == 0 and "Withdrew R-H-1, R-P-1" in result.output
    assert "objects" not in run("validate", workspace=verdicts).output


def test_a_reviewer_says_what_they_got_themselves(verdicts):
    result = run("review", "P-1", "--agree", "--found", "0.029", "--by", "ben", workspace=verdicts)
    assert result.exit_code == 0, result.output
    assert reviews(verdicts)["P-1"].found == 0.029
    several = run("review", "P-1", "P-2", "--agree", "--found", "1", "--by", "cy", workspace=verdicts)
    assert several.exit_code == 2 and "--found goes with a single ID" in several.output


def test_reviews_are_listed_with_where_they_stand(verdicts):
    run("review", "P-1", "--disagree", "--note", "No control", "--by", "ben", workspace=verdicts)
    listed = json.loads(run("list", "reviews", "--json", workspace=verdicts).output)
    assert [item["state"] for item in listed["items"]] == ["open"]
    run("review", "R-P-1", "--reply", "There is one", "--by", "ana", workspace=verdicts)
    assert "state: answered" in run("show", "R-P-1", workspace=verdicts).output


def test_review_needs_a_name(verdicts, monkeypatch):
    from episteme.interfaces.cli import reviewing
    monkeypatch.setattr(reviewing, "git_name", lambda workspace: None)
    result = run("review", "P-1", "--agree", workspace=verdicts)
    assert result.exit_code == 2 and "--by NAME" in result.output


def test_findings_alike_are_shown_once_with_where_they_are(tmp_path):
    with ep.connect(workspace=tmp_path, raise_on_error=True) as client:
        for number in range(3):
            client.register_assumption(f"A-{number}", "holds", type="empirical")
    text = run("validate", workspace=tmp_path).output
    assert "×3  3 assumptions  Empirical assumption has no falsifiable consequence" in text
    assert text.count("no falsifiable consequence") == 1
    codes = {f.source.partition("/")[2]: f.code for f in ep.connect(workspace=tmp_path).validate()}
    assert ", ".join(f"{name} {code}" for name, code in sorted(codes.items())) in text


@pytest.mark.parametrize("storage, warned", [
    ("postgresql://ana:secret@host/db", True), ("postgresql://ana@host/db?password=secret", True),
    ("postgresql://ana:${PASSWORD}@host/db", False), ("postgresql://ana@host:5432/db?password=${PASSWORD}", False),
    ("postgresql://host:5432/db", False), ("postgresql://ana@host:5432/db", False), ("sqlite:records/r.db", False),
])
def test_a_password_in_the_settings_is_pointed_out(tmp_path, monkeypatch, storage, warned):
    monkeypatch.setattr(ep.client.Workspace, "move_to", lambda self, setting: None)
    run("init", str(tmp_path))
    result = run("move", storage, "-w", str(tmp_path))
    assert result.exit_code == 0
    assert ("out of git" in result.output) == warned


def test_status_puts_details_under_the_text_where_they_do_not_fit_beside_it(workspace):
    with ep.connect(workspace=workspace, agent_id="ana", raise_on_error=True) as client:
        client.register_hypothesis("H-2", "Runoff feeds algae", source="Smith 2024")
        client.register_discovery("D-1", "Algae use up the oxygen", "2026-12-01", "word " * 60, "Big")
    narrow = CliRunner(env={"COLUMNS": "80"})
    lines = narrow.invoke(cli, ["status", "--workspace", str(workspace)]).output.splitlines()
    assert max(map(len, lines)) <= 80
    title = next(number for number, line in enumerate(lines) if line.startswith("D-1"))
    assert lines[title].split(maxsplit=1)[1].strip() == "Algae use up the oxygen"
    assert lines[title + 1].strip().startswith("2026-12-01: word")
    assert any("Runoff feeds algae  [Smith 2024]" in line for line in lines)
