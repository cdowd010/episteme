"""The architecture rules, as far as the code can show whether they are kept.

``CLAUDE.md`` and ``TRACKER.md`` say what they are and why. What is checked
here is read from the source, so nothing has to be run for it.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

SOURCE = Path(__file__).parents[1] / "src" / "episteme"

MAY_IMPORT = {
    "epistemic": set(),
    "controlplane": {"epistemic"},
    "adapters": {"epistemic"},
    "views": {"epistemic"},
    "config": {"epistemic"},
    "client": {"epistemic", "controlplane", "adapters", "config"},
    "interfaces": {"epistemic", "controlplane", "adapters", "config", "client", "views"},
}
"""The parts of the package, and which others each may import."""

OPTIONAL = {"click": "interfaces/cli", "rich": "interfaces/cli", "mcp": "interfaces/mcp",
            "pydantic": "interfaces/mcp", "psycopg": "adapters/postgres.py"}
"""Packages that not everyone installs, and the only place that may import each."""

OUTSIDE = {"os", "pathlib", "io", "shutil", "tempfile", "subprocess", "socket", "urllib", "http",
           "sqlite3", "time", "threading", "logging"}
"""Modules that lead to files, the network, other processes or the clock."""


def modules() -> Iterator[tuple[str, Path]]:
    for path in sorted(SOURCE.rglob("*.py")):
        parts = path.relative_to(SOURCE.parent).with_suffix("").parts
        yield ".".join(parts[:-1] if parts[-1] == "__init__" else parts), path


NAMES = {name for name, _ in modules()}


def imports(name: str, path: Path, *, when_loaded: bool = False) -> Iterator[str]:
    """Yield what a module imports: modules of this package by full name.

    With ``when_loaded``, not what it imports only for type hints or when a
    function is called.
    """
    package = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]

    def within(node: ast.AST) -> Iterator[ast.AST]:
        for child in ast.iter_child_nodes(node):
            later = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) or (
                isinstance(child, ast.If) and "TYPE_CHECKING" in ast.dump(child.test)
            )
            if not (when_loaded and later):
                yield child
                yield from within(child)

    for node in within(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            above = package[:len(package) - node.level + 1] if node.level else []
            base = ".".join([*above, *([node.module] if node.module else [])])
            for alias in node.names:
                yield f"{base}.{alias.name}" if f"{base}.{alias.name}" in NAMES else base


def part(module: str) -> str | None:
    """Return which part of the package a module belongs to, if any."""
    root, _, rest = module.partition(".")
    return rest.partition(".")[0] or None if root == "episteme" else None


@pytest.mark.parametrize("name, path", [pair for pair in modules() if part(pair[0]) in MAY_IMPORT])
def test_dependencies_point_inward(name: str, path: Path) -> None:
    own = part(name)
    astray = {
        other for other in imports(name, path)
        if part(other) in MAY_IMPORT and part(other) not in {own, *MAY_IMPORT[own]}
    }
    assert not astray, f"{own} may only import {sorted(MAY_IMPORT[own]) or 'from itself'}"


def test_every_part_has_a_place_in_the_layers() -> None:
    parts = {part(name) for name in NAMES} - {None, "__main__"}
    assert parts == set(MAY_IMPORT)


def test_no_module_needs_itself_to_load() -> None:
    needs = {name: set(imports(name, path, when_loaded=True)) & NAMES for name, path in modules()}
    while leaves := {name for name, others in needs.items() if not others - {name}}:
        needs = {name: others - leaves for name, others in needs.items() if name not in leaves}
    assert not needs, "these import each other in a circle"


@pytest.mark.parametrize("name, path", [
    pair for pair in modules() if part(pair[0]) in ("epistemic", "controlplane", "views")
])
def test_only_adapters_and_what_uses_them_reach_the_outside(name: str, path: Path) -> None:
    reached = {module.partition(".")[0] for module in imports(name, path)} & OUTSIDE
    tree = ast.parse(path.read_text(encoding="utf-8"))
    from_pathlib = {
        alias.name for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "pathlib" for alias in node.names
    }
    if from_pathlib == {"PurePosixPath"}:
        reached -= {"pathlib"}      # it takes a path apart, and opens nothing
    assert not reached
    calls = {
        ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)
    }
    assert not calls & {"open", "print", "input"}
    if part(name) == "epistemic":
        assert not calls & {"date.today", "datetime.now", "datetime.today"}, "the kernel has no clock"


@pytest.mark.parametrize("package, place", OPTIONAL.items())
def test_optional_packages_stay_where_they_are_needed(package: str, place: str) -> None:
    users = {
        path.relative_to(SOURCE).as_posix() for name, path in modules()
        if any(other.partition(".")[0] == package for other in imports(name, path))
    }
    assert users
    assert all(user.startswith(place) for user in users)


def test_only_the_gateway_changes_the_graph() -> None:
    """Outside the kernel, only its steps call what makes a changed graph."""
    changes = {"register", "update", "transition", "remove", "record_analysis_result"}
    found = {}
    for name, path in modules():
        if part(name) in ("epistemic", None):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in changes
                and "graph" in ast.unparse(node.func.value)
            ):
                found.setdefault(name, set()).add(node.func.attr)
    assert set(found) == {"episteme.controlplane._steps"}
    assert not {
        name for name, path in modules()
        if part(name) in ("epistemic", "controlplane", "views", "interfaces")
        and "EpistemicGraphPort" in path.read_text(encoding="utf-8")
    } - {
        "episteme.epistemic.ports", "episteme.epistemic._ports_graph",
        "episteme.epistemic._ports_storage", "episteme.controlplane.factory",
        "episteme.controlplane.gateway", "episteme.controlplane._steps",
        "episteme.controlplane._batches",
    }, "what only reads the graph asks for a GraphReader"
    users = {
        used: {name for name, path in modules() if f"episteme.controlplane.{used}" in imports(name, path)}
        for used in ("_steps", "_batches")
    }
    assert users == {
        "_steps": {"episteme.controlplane.gateway", "episteme.controlplane._batches"},
        "_batches": {"episteme.controlplane.gateway"},
    }
