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


@pytest.mark.parametrize("code", sections("README.md", "#{2,3}"))
def test_readme(code, tmp_path, monkeypatch, capsys):
    """The scripts do not check results, so failures are made to raise."""
    monkeypatch.chdir(tmp_path)
    connect = ep.connect
    monkeypatch.setattr(ep, "connect", lambda **options: connect(**{"raise_on_error": True, **options}))
    exec(compile(code, "README.md", "exec"), {})


@pytest.mark.parametrize("code", sections("AGENT_PATTERNS.md", "##"))
def test_agent_patterns(code, tmp_path, monkeypatch):
    """The scripts assert what the text says."""
    monkeypatch.chdir(tmp_path)
    exec(compile(code, "AGENT_PATTERNS.md", "exec"), {})


@pytest.mark.parametrize("name", ["README.md", "EXAMPLES.md", "AGENT_PATTERNS.md", "TRACKER.md"])
def test_code_fences_are_closed(name):
    """An unclosed fence swallows the text after it."""
    opened = None
    for number, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("```"):
            assert opened is None or line.strip() == "```", f"{name}:{opened} is never closed"
            opened = number if opened is None else None
    assert opened is None, f"{name}:{opened} is never closed"
