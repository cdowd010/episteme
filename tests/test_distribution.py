"""What is published along with the package: the Claude Code plugin and the MCP registry entry."""
from __future__ import annotations

import json
from pathlib import Path
import re
import tomllib

import pytest

import episteme

ROOT = Path(__file__).parent.parent
PLUGIN = ROOT / "plugins" / "episteme"
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_every_listing_gives_the_package_version():
    registry = load(ROOT / "server.json")
    assert registry["version"] == registry["packages"][0]["version"] == episteme.__version__
    assert load(PLUGIN / ".claude-plugin" / "plugin.json")["version"] == episteme.__version__


def test_the_registry_runs_the_server_from_the_package():
    registry = load(ROOT / "server.json")
    [package] = registry["packages"]
    assert (package["registryType"], package["identifier"]) == ("pypi", PROJECT["name"])
    assert PROJECT["scripts"][PROJECT["name"]] == PROJECT["scripts"]["episteme-mcp"]
    extras = PROJECT["optional-dependencies"]
    assert [
        (argument["name"], argument["value"]) for argument in package["runtimeArguments"]
    ] == [("--with", needed) for needed in (*extras["mcp"], *extras["postgres"])]
    assert len(registry["description"]) <= 100
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert re.search(rf"mcp-name: {re.escape(registry['name'])}\s", readme)


def test_the_marketplace_lists_the_plugin_under_its_own_name():
    [entry] = load(ROOT / ".claude-plugin" / "marketplace.json")["plugins"]
    assert (ROOT / entry["source"]).resolve() == PLUGIN.resolve()
    assert load(PLUGIN / ".claude-plugin" / "plugin.json")["name"] == entry["name"]


def test_the_plugin_runs_the_published_server_in_the_project():
    [(name, server)] = load(PLUGIN / ".mcp.json")["mcpServers"].items()
    assert (name, server["command"]) == ("episteme", "uvx")
    assert server["args"] == [
        "--from", f"{PROJECT['name']}[mcp,postgres]",
        "episteme-mcp", "--workspace", "${CLAUDE_PROJECT_DIR}",
        "--agent-id", "${user_config.agent_id}",
    ]


def test_claude_has_a_name_in_the_record_that_everyone_can_choose():
    asked = load(PLUGIN / ".claude-plugin" / "plugin.json")["userConfig"]
    assert set(asked) == {"agent_id"} and asked["agent_id"]["default"] == "claude"


def test_the_skill_says_when_it_applies_and_names_only_what_exists(tmp_path):
    pytest.importorskip("mcp")
    import asyncio

    from mcp import Client

    from episteme.controlplane.gateway import RESOURCE_SPECS
    from episteme.epistemic.codec import ENTITY_TYPES
    from episteme.epistemic.model import AdjudicationRationale
    from episteme.epistemic.types import EvidenceKind, Fault, HypothesisStatus, PredictionStatus
    from episteme.interfaces.mcp.server import build_server

    async def offered():
        async with Client(build_server(tmp_path, agent_id="claude")) as client:
            listed = (await client.list_tools()).tools
        return {tool.name: set(tool.input_schema.get("properties", {})) for tool in listed}

    tools = asyncio.run(offered())
    text = (PLUGIN / "skills" / "research-record" / "SKILL.md").read_text(encoding="utf-8")
    _, front, body = text.split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in front.strip().splitlines())
    assert fields["name"] == "research-record" and len(fields["description"]) <= 1536
    known = {
        *tools, *(name for parameters in tools.values() for name in parameters),
        *RESOURCE_SPECS,
        *(m.value for enum in (PredictionStatus, HypothesisStatus, EvidenceKind, Fault) for m in enum),
        *(f for cls in (*ENTITY_TYPES.values(), AdjudicationRationale) for f in cls.__dataclass_fields__),
        "for_you", "left_out", "findings", "conflict", "similar", "true", "episteme",
    }
    named = set(re.findall(r"`([a-z_]+)`", body))
    assert named <= known, named - known
    assert {"status", "describe", "register", "record_run", "set"} <= named


def test_commands_run_through_uvx_bring_what_they_need():
    needs = {
        command: target.split(":")[0].rpartition(".")[2]
        for command, target in PROJECT["scripts"].items()
    }
    docs = [ROOT / "README.md", ROOT / "AGENT_PATTERNS.md", ROOT / "EXAMPLES.md",
            PLUGIN / "skills" / "research-record" / "SKILL.md"]
    runs = [
        (doc.name, spec, extras, command)
        for doc in docs
        for spec, extras, command in re.findall(
            r'--from\s+"?([\w-]+)(?:\[([\w,]+)\])?"?\s+([\w-]+)', doc.read_text(encoding="utf-8")
        )
    ]
    assert runs
    for doc, spec, extras, command in runs:
        assert spec == PROJECT["name"], doc
        assert needs[command] in extras.split(","), f"{doc}: {command} needs [{needs[command]}]"
