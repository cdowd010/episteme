"""The files of a project, such as the scripts of its analyses."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path


class ProjectFiles:
    """``FileVersions`` for the files in a folder.

    Args:
        root: The project's folder, which paths start from.
    """

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root).resolve()

    def version_of(self, path: str) -> str | None:
        """Return a hash of a file. ``None`` if there is none, or not in the folder."""
        file = (self._root / path).resolve()
        if not file.is_relative_to(self._root) or not file.is_file():
            return None
        return f"sha256:{sha256(file.read_bytes()).hexdigest()[:16]}"


__all__ = ["ProjectFiles"]
