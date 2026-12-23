"""Generated view surfaces with incremental SHA-256 caching.

Orchestrates the rendering of an epistemic graph into human-readable files
(markdown tables, summary views, etc.). Does nothing if neither the graph nor
the files have changed since the last run.

This module performs I/O (cache reads/writes, file output) and therefore
lives in the control plane rather than the read-only views layer.

Does NOT mutate the epistemic graph.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .. import __version__
from ._gateway_catalog import RESOURCE_SPECS
from ..epistemic.codec import content_hash
from ..epistemic.ports import EpistemicGraphPort, GraphRenderer


def compute_fingerprint(graph: EpistemicGraphPort) -> str:
    """Compute a SHA-256 fingerprint of the graph's entities.

    Changes when any entity is added, removed, or modified. Saving the graph
    does not change it, nor does the order in which things were registered.

    Args:
        graph: The epistemic graph to fingerprint.

    Returns:
        str: A hex-encoded SHA-256 digest.
    """
    return content_hash({
        spec.collection_attr: getattr(graph, spec.collection_attr)
        for spec in RESOURCE_SPECS.values()
    })


def load_render_cache(cache_path: Path) -> dict[str, str]:
    """Load the ``{surface_name: seal}`` cache from disk.

    Args:
        cache_path: Path to the render cache JSON file.

    Returns:
        dict[str, str]: The cached seals. Empty if the file does not exist or
            cannot be read: then everything is simply rendered again.
    """
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cache if isinstance(cache, dict) else {}


def save_render_cache(cache_path: Path, cache: dict[str, str]) -> None:
    """Persist the render cache to disk.

    Args:
        cache_path: Path to the render cache JSON file. Its directory is
            created if needed.
        cache: The ``{surface_name: seal}`` mapping to persist.
    """
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


def render_all(
    graph: EpistemicGraphPort,
    renderer: GraphRenderer,
    output_dir: Path,
    *,
    cache_path: Path | None = None,
    force: bool = False,
) -> dict[str, bool]:
    """Render all surfaces to files, leaving alone what is up to date.

    The cache holds a seal for each surface: a hash over the graph, the
    renderer, and the file's content. If all seals still hold, nothing is
    rendered. A file that was edited or deleted breaks its seal, and is
    restored.

    Args:
        graph: The epistemic graph to render.
        renderer: The view renderer that produces the surfaces.
        output_dir: Directory to write the files to. Created if needed.
        cache_path: Path to the render cache file. If ``None``, everything is
            rendered, though still only written if it differs.
        force: Render and write everything regardless.

    Returns:
        dict[str, bool]: ``{surface_name: was_written}`` for each surface.
    """
    origin = [compute_fingerprint(graph), type(renderer).__qualname__, __version__]

    def seal(content: bytes) -> str:
        return hashlib.sha256("\n".join(origin).encode() + b"\n" + content).hexdigest()

    cached = {} if force or cache_path is None else load_render_cache(cache_path)
    if cached and all(
        seal(_read(output_dir / name)) == expected for name, expected in cached.items()
    ):
        return dict.fromkeys(cached, False)

    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, bool] = {}
    seals: dict[str, str] = {}
    for artifact in renderer.render(graph):
        content = artifact.to_bytes()
        path = output_dir / artifact.name
        written[artifact.name] = force or _read(path) != content
        if written[artifact.name]:
            path.write_bytes(content)
        seals[artifact.name] = seal(content)
    if cache_path is not None:
        save_render_cache(cache_path, seals)
    return written


def _read(path: Path) -> bytes:
    """Return a file's content, or nothing if there is no such file."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


__all__ = ["compute_fingerprint", "load_render_cache", "render_all", "save_render_cache"]
