"""The code in the documentation runs, and does what the text says it does.

Each section of EXAMPLES.md starts with an empty graph. A gateway call is
expected to succeed unless the comment under it says ``# → error`` or
``# → BLOCKED``. Where the comment quotes ``data["result"] = ...``, that has to
be what the query returned.
"""
from __future__ import annotations

import ast
from pathlib import Path
import re

import pytest

import episteme as ep
from episteme.controlplane.gateway import GatewayResult

ROOT = Path(__file__).parent.parent
_QUOTED_RESULT = 'data["result"] = '


def sections(name, heading):
    """Split a document at its headings, keeping the parts that hold Python."""
    text = (ROOT / name).read_text(encoding="utf-8")
    found = []
    for part in re.split(rf"(?m)^(?={heading} )", text):
        blocks = re.findall(r"^```python\n(.*?)^```", part, re.S | re.M)
        if blocks:
            found.append(pytest.param("\n".join(blocks), id=part.splitlines()[0].strip("# ")[:40]))
    return found


def comments_after(lines, statement, following):
    """Return the comment lines between a statement and the one after it."""
    end = following.lineno - 1 if following else len(lines)
    return [
        line.strip().removeprefix("#").removeprefix(" ")
        for line in lines[statement.end_lineno:end] if line.strip().startswith("#")
    ]


def quoted_result(comments):
    """Read the value of a ``data["result"] = ...`` comment, if there is one."""
    for start, line in enumerate(comments):
        if line.startswith(_QUOTED_RESULT):
            for end in range(start + 1, len(comments) + 1):
                try:
                    return True, ast.literal_eval(
                        "\n".join(comments[start:end]).removeprefix(_QUOTED_RESULT))
                except SyntaxError:
                    continue
            raise AssertionError(f"Cannot read the quoted result: {line}")
    return False, None


def run(code, namespace):
    lines = code.splitlines()
    body = ast.parse(code).body
    checked = 0
    for statement, following in zip(body, [*body[1:], None]):
        value = None
        if isinstance(statement, (ast.Expr, ast.Assign)):
            value = eval(compile(ast.Expression(statement.value), "docs", "eval"), namespace)
            if isinstance(statement, ast.Assign):
                namespace[statement.targets[0].id] = value
        else:
            exec(compile(ast.Module([statement], []), "docs", "exec"), namespace)
        if not isinstance(value, GatewayResult):
            continue

        comments = comments_after(lines, statement, following)
        said = re.search(r"^→ (ok|error|BLOCKED)\b", "\n".join(comments), re.M)
        source = ast.get_source_segment(code, statement)
        assert value.status == (said[1] if said else "ok"), f"{source}\n{value.message}"
        quotes, expected = quoted_result(comments)
        if quotes:
            assert value.data["result"] == expected, source
        checked += 1
    return checked


@pytest.mark.parametrize("code", sections("EXAMPLES.md", "#{2,3}"))
def test_examples(code, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert run(code, {"gateway": ep.connect().gateway}) or "connect(" in code


def shown(name):
    """Return the output that a document shows, with the spacing evened out."""
    text = (ROOT / name).read_text(encoding="utf-8")
    return [_evened(block) for block in re.findall(r"^```text\n(.*?)^```", text, re.S | re.M)]


def _evened(text):
    return " ".join(text.split())


def test_the_readme_shows_what_really_happens(tmp_path, monkeypatch):
    pytest.importorskip("click")
    pytest.importorskip("rich")
    from click.testing import CliRunner

    from episteme.interfaces.cli.app import cli

    workspace = tmp_path / "lake"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("COLUMNS", "120")
    assert CliRunner().invoke(cli, ["init"]).exit_code == 0
    [example] = [example.values[0] for example in sections("README.md", "##")]
    exec(compile(example, "README.md", "exec"), {})
    status, refusal = shown("README.md")
    assert _evened(CliRunner().invoke(cli, ["status"]).stdout).startswith(status)

    # The other hypothesis in the picture.
    agent = ep.connect(agent_id="claude", agent_rules=True)
    agent.register_hypothesis("H-3", "The water gets too warm in summer")
    agent.register_prediction("P-3", "water temperature in July, in °C", "> 20", hypothesis_ids=["H-3"],
                              evidence_kind="novel_prediction")
    agent.register_analysis("AN-1", path="temperature.py")
    agent.record_run(
        "AN-1", 17.8, observation_id="O-3", description="Mean of July", predictions=["P-3"], git_sha="4f1c2ab",
    )
    with pytest.raises(ep.client.EpistemeClientError) as refused:
        agent.set_prediction(
            "P-3", status="confirmed", observed=17.8,
            adjudication_rationale={"text": "Warm enough", "evidence_refs": ["O-3"]},
        )
    assert refused.value.message == refusal


def test_the_guide_shows_what_really_happens(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    [example] = [example.values[0] for example in sections("docs/guide.md", "##")]
    exec(compile(example, "guide.md", "exec"), {})
    assert [_evened(capsys.readouterr().out)] == shown("docs/guide.md")


@pytest.mark.parametrize("code", sections("AGENT_PATTERNS.md", "##"))
def test_agent_patterns(code, tmp_path, monkeypatch):
    """The scripts assert what the text says."""
    monkeypatch.chdir(tmp_path)
    exec(compile(code, "AGENT_PATTERNS.md", "exec"), {})


DOCUMENTS = [
    "README.md", "EXAMPLES.md", "AGENT_PATTERNS.md", "TRACKER.md", "docs/guide.md", "docs/storage.md",
]


@pytest.mark.parametrize("name", DOCUMENTS)
def test_code_fences_are_closed(name):
    """An unclosed fence swallows the text after it."""
    opened = None
    for number, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("```"):
            assert opened is None or line.strip() == "```", f"{name}:{opened} is never closed"
            opened = number if opened is None else None
    assert opened is None, f"{name}:{opened} is never closed"


def _anchors(path):
    """Return what GitHub calls the headings of a document."""
    headings = re.findall(r"^#+ (.*)$", path.read_text(encoding="utf-8"), re.M)
    return {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings}


@pytest.mark.parametrize("name", DOCUMENTS)
def test_links_lead_somewhere(name):
    """Links to files here, also those spelled out in full, as PyPI needs them."""
    here = ROOT / name
    missing = []
    for link in re.findall(r"\]\(([^)\s]+)\)", here.read_text(encoding="utf-8")):
        path, _, anchor = link.partition("#")
        full = re.match(r"https://(?:github\.com|raw\.githubusercontent\.com)/cdowd010/episteme/(?:blob/)?main/(.*)", path)
        if full:
            target = ROOT / full[1]
        elif "://" in path:
            continue
        else:
            assert name != "README.md" or not path, f"PyPI cannot follow {link}"
            target = here.parent / path if path else here
        # The package has no benchmarks in it.
        if not target.exists() and "benchmarks" not in path or anchor and anchor not in _anchors(target):
            missing.append(link)
    assert not missing
