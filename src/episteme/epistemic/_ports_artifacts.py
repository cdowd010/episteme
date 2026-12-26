"""What renderers and exporters produce, whoever puts it somewhere."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import json
from typing import Protocol

from ._ports_graph import GraphReader


@dataclass(frozen=True)
class Artifact:
    """A page or a table, on its way to wherever whoever asked for it puts it.

    Attributes:
        name: What to call it, such as ``"predictions.md"``.
        content: What is in it: text, bytes, or structured data.
    """

    name: str
    content: object

    def to_bytes(self) -> bytes:
        """Return the content as it goes into a file.

        Text is encoded as UTF-8, and structured data becomes JSON.
        """
        if isinstance(self.content, bytes):
            return self.content
        if isinstance(self.content, str):
            return self.content.encode("utf-8")
        return (json.dumps(self.content, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


class GraphRenderer(Protocol):
    """Generate human-readable artifacts from the epistemic graph.

    Renderers produce markdown tables, summary views, or other
    human-readable formats from the graph. ``adapters.pages.render_all``
    writes them to files.
    """

    def render(self, graph: GraphReader) -> Iterable[Artifact]:
        """Return rendered artifacts.

        Args:
            graph: The epistemic graph to render.

        Returns:
            Iterable[Artifact]: A stream of rendered artifacts (e.g.
                one per markdown section or output file).
        """
        ...


__all__ = ["Artifact", "GraphRenderer"]
