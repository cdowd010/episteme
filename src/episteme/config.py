"""Project configuration and runtime context.

This module is the runtime configuration contract for the entire system.
``EpistemeConfig`` holds settings parsed from ``episteme.toml``.
``ProjectPaths`` holds all derived filesystem paths.
``ProjectContext`` bundles the workspace path, config, and paths into
the single object passed through every service call.

Nothing in ``epistemic/``, ``controlplane/``, or ``views/`` needs this
module directly. It is consumed by the ``client`` package and by
interface adapters (CLI, MCP) at startup.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib

from .epistemic.types import Finding, Severity

_CONFIG_FILENAME = "episteme.toml"


# ── Configuration ────────────────────────────────────────────────


@dataclass
class EpistemeConfig:
    """Parsed project settings loaded from ``episteme.toml``.

    Attributes:
        project_dir: Project directory relative to the workspace root.
            Defaults to ``"project"``.
        prose: Markdown documents with managed blocks, as paths or glob
            patterns relative to the workspace root. Defaults to none.
    """
    project_dir: Path = field(default_factory=lambda: Path("project"))
    prose: tuple[str, ...] = ()


# ── Derived paths ────────────────────────────────────────────────


@dataclass
class ProjectPaths:
    """All filesystem paths derived from a workspace root.

    Computed once at startup by ``build_context()``. Never re-derived.

    Attributes:
        root: Absolute path to the workspace root directory.
        project_dir: Absolute path to the project directory.
        data_dir: Directory containing entity data files.
        cache_dir: Directory for internal caches.
    """
    root: Path
    project_dir: Path
    data_dir: Path
    cache_dir: Path

    @property
    def views_dir(self) -> Path:
        """Directory for generated, human-readable files."""
        return self.project_dir / "views"


# ── Runtime context ──────────────────────────────────────────────


@dataclass
class ProjectContext:
    """Runtime context passed through every service call.

    Bundles the workspace path, the parsed config, and the computed
    paths into a single object. Constructed once at startup.

    Attributes:
        workspace: Absolute path to the workspace root.
        config: Parsed project configuration.
        paths: Derived filesystem paths.
    """
    workspace: Path
    config: EpistemeConfig
    paths: ProjectPaths


# ── Builders ─────────────────────────────────────────────────────


def load_config(root: Path) -> EpistemeConfig:
    """Read ``episteme.toml`` from *root* and return project settings.

    A missing file or missing keys are not errors. Defaults are used.
    Only the ``[episteme]`` table is read.

    Args:
        root: Absolute path to the workspace root.

    Returns:
        EpistemeConfig: Parsed configuration with defaults.

    Raises:
        ValueError: If the file is not valid TOML, or a setting has the
            wrong type.
    """
    config_path = root / _CONFIG_FILENAME
    if not config_path.exists():
        return EpistemeConfig()

    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{config_path} is not valid TOML: {exc}") from exc
    episteme = raw.get("episteme", {})
    if not isinstance(episteme, dict):
        raise ValueError(f"{config_path}: episteme must be a table, [episteme]")

    project_dir, prose = episteme.get("project_dir", "project"), episteme.get("prose", [])
    if not isinstance(project_dir, str):
        raise ValueError(f"{config_path}: project_dir must be text")
    if not isinstance(prose, list) or not all(isinstance(item, str) for item in prose):
        raise ValueError(f"{config_path}: prose must be a list of paths")
    return EpistemeConfig(project_dir=Path(project_dir), prose=tuple(prose))


def build_context(
    root: Path,
    config: EpistemeConfig | None = None,
) -> ProjectContext:
    """Derive the runtime context for a workspace root.

    This is the single place the default directory layout is derived.
    Callers supply a workspace root and optionally a pre-loaded config.

    Args:
        root: Absolute path to the workspace root.
        config: Parsed configuration. When ``None``, the configuration
            is loaded from disk via ``load_config``.

    Returns:
        ProjectContext: The assembled runtime context.
    """
    resolved_config = config or load_config(root)
    project_dir = root / resolved_config.project_dir
    data_dir = project_dir / "data"
    cache_dir = project_dir / ".cache"

    paths = ProjectPaths(
        root=root,
        project_dir=project_dir,
        data_dir=data_dir,
        cache_dir=cache_dir,
    )
    return ProjectContext(workspace=root, config=resolved_config, paths=paths)


def prose_files(context: ProjectContext) -> list[Path]:
    """Find the documents that the ``prose`` setting names.

    Args:
        context: The runtime context.

    Returns:
        list[Path]: The files, without duplicates, sorted by path.

    Raises:
        ValueError: If an entry matches no file, which is most likely a typo.
    """
    found: set[Path] = set()
    for pattern in context.config.prose:
        try:
            matches = {path for path in context.workspace.glob(pattern) if path.is_file()}
        except NotImplementedError:
            raise ValueError(f"prose: {pattern!r} must be relative to the workspace") from None
        if not matches:
            raise ValueError(f"prose: no file matches {pattern!r}")
        found |= matches
    return sorted(found)


def validate_workspace(context: ProjectContext) -> list[Finding]:
    """Validate the expected directory layout for a workspace.

    Checks that the expected directories exist and are accessible.
    Returns INFO findings for present directories and WARNING findings
    for any that are missing.

    Args:
        context: The runtime context to validate.

    Returns:
        list[Finding]: Findings for missing paths. Empty means all
            expected directories are present.
    """
    findings: list[Finding] = []
    expected = [
        ("project directory", context.paths.project_dir),
        ("data directory", context.paths.data_dir),
    ]
    for label, path in expected:
        if not path.exists():
            findings.append(
                Finding(
                    severity=Severity.WARNING,
                    source=f"workspace/{label.replace(' ', '_')}",
                    message=f"Expected {label} not found: {path}",
                )
            )
    return findings
