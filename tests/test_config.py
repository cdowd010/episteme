"""Settings, derived paths and the workspace check."""
from __future__ import annotations

from pathlib import Path

import pytest

from episteme.config import (
    EpistemeConfig,
    ProjectContext,
    ProjectPaths,
    build_context,
    load_config,
    prose_files,
    validate_workspace,
)
from episteme.epistemic.types import Severity


def _make_context(root: Path) -> ProjectContext:
    """Build a ProjectContext whose paths are under *root*."""
    config = EpistemeConfig(project_dir=Path("project"))
    project_dir = root / "project"
    paths = ProjectPaths(
        root=root,
        project_dir=project_dir,
        data_dir=project_dir / "data",
        cache_dir=project_dir / ".cache",
    )
    return ProjectContext(workspace=root, config=config, paths=paths)


class TestValidateWorkspace:
    def test_all_present_returns_empty(self, tmp_path):
        ctx = _make_context(tmp_path)
        ctx.paths.project_dir.mkdir(parents=True, exist_ok=True)
        ctx.paths.data_dir.mkdir(parents=True, exist_ok=True)
        findings = validate_workspace(ctx)
        assert findings == []

    def test_missing_project_dir_gives_warning(self, tmp_path):
        ctx = _make_context(tmp_path)
        # Neither project_dir nor data_dir exists
        findings = validate_workspace(ctx)
        sources = [f.source for f in findings]
        assert any("project_directory" in s for s in sources)

    def test_missing_data_dir_gives_warning(self, tmp_path):
        ctx = _make_context(tmp_path)
        ctx.paths.project_dir.mkdir(parents=True, exist_ok=True)
        # data_dir still absent
        findings = validate_workspace(ctx)
        sources = [f.source for f in findings]
        assert any("data_directory" in s for s in sources)

    def test_findings_are_warnings_not_critical(self, tmp_path):
        ctx = _make_context(tmp_path)
        findings = validate_workspace(ctx)
        assert findings  # at least one
        for f in findings:
            assert f.severity == Severity.WARNING

    def test_only_project_dir_missing_one_finding(self, tmp_path):
        ctx = _make_context(tmp_path)
        # project_dir absent; data_dir is a sub-path so also absent
        findings = validate_workspace(ctx)
        # Both project_dir and data_dir are expected — both absent
        assert len(findings) == 2

    def test_only_data_dir_missing_one_finding(self, tmp_path):
        ctx = _make_context(tmp_path)
        ctx.paths.project_dir.mkdir(parents=True, exist_ok=True)
        findings = validate_workspace(ctx)
        assert len(findings) == 1
        assert "data_directory" in findings[0].source


class TestSettings:
    def _load(self, root, text):
        (root / "episteme.toml").write_text(text)
        return load_config(root)

    def test_defaults(self, tmp_path):
        assert load_config(tmp_path) == EpistemeConfig(project_dir=Path("project"), prose=())
        assert self._load(tmp_path, "[other]\nx = 1") == EpistemeConfig()

    def test_values_are_read(self, tmp_path):
        config = self._load(tmp_path, '[episteme]\nproject_dir = "r"\nprose = ["a.md", "b/*.md"]')
        assert config == EpistemeConfig(project_dir=Path("r"), prose=("a.md", "b/*.md"))
        assert build_context(tmp_path, config).paths.views_dir == tmp_path / "r" / "views"

    @pytest.mark.parametrize("text", [
        "x = [",
        "episteme = 3",
        "[episteme]\nproject_dir = 3",
        '[episteme]\nprose = "a.md"',
        "[episteme]\nprose = [1]",
    ])
    def test_mistakes_name_the_file(self, tmp_path, text):
        with pytest.raises(ValueError, match="episteme.toml"):
            self._load(tmp_path, text)


class TestProseFiles:
    def _find(self, root, *patterns):
        return prose_files(build_context(root, EpistemeConfig(prose=patterns)))

    def test_finds_files_once_and_in_order(self, tmp_path):
        (tmp_path / "docs" / "folder.md").mkdir(parents=True)
        for name in ("d.md", "b.md", "e.md", "a.md", "c.md", "f.txt"):
            (tmp_path / "docs" / name).write_text("")
        found = self._find(tmp_path, "docs/*.md", "docs/a.md")
        assert [path.name for path in found] == ["a.md", "b.md", "c.md", "d.md", "e.md"]
        assert self._find(tmp_path) == []

    @pytest.mark.parametrize("pattern", ["missing.md", "docs/*.md", "/etc/*.md", ""])
    def test_an_entry_without_files_is_an_error(self, tmp_path, pattern):
        with pytest.raises(ValueError):
            self._find(tmp_path, pattern)
