"""Blocks in handwritten Markdown files that are kept in step with the graph.

A block is marked in the document, and everything between the marks belongs to
Episteme. The rest of the document is never touched::

    <!-- episteme: predictions -->
    <!-- /episteme -->
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil

from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import Finding, Severity

_BEGIN = re.compile(r"\s*<!--\s*episteme:\s*(.*?)\s*-->\s*")
_END = re.compile(r"\s*<!--\s*/episteme\s*-->\s*")
_FENCE = re.compile(r"\s{0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class _Block:
    """A managed block, and what ought to be in it.

    Attributes:
        source: The document and the line on which the block begins.
        name: What the block shows, e.g. ``"predictions"``.
        in_step: Whether the document has what it ought to have.
        problem: Why the block cannot be rendered, if it cannot.
    """

    source: str
    name: str
    in_step: bool = False
    problem: str | None = None


class MarkdownProseSync:
    """``ProseSync`` for managed blocks in Markdown files.

    Marks inside a code fence are left alone, so that a document can explain
    how they work.

    Args:
        files: The documents to keep in step.
        render_block: Produces a block's content from the graph and the
            block's name. Raises ``ValueError`` if it cannot.
        root: Directory that documents are named relative to in reports.
    """

    def __init__(
        self,
        files: Iterable[Path],
        render_block: Callable[[EpistemicGraphPort, str], str],
        *,
        root: Path,
    ) -> None:
        self._files = list(files)
        self._render_block = render_block
        self._root = root

    def sync(self, graph: EpistemicGraphPort, *, dry_run: bool = False) -> dict[str, object]:
        """Bring all blocks in step with the graph.

        If any block cannot be rendered, no document is changed.

        Args:
            graph: The epistemic graph to derive the blocks from.
            dry_run: Report what would change, without changing it.

        Returns:
            dict[str, object]: ``{"notes.md:12 predictions": was_updated}``
                for each block.

        Raises:
            ValueError: If a block cannot be rendered or has no end. Names
                all of them.
            OSError: If a document cannot be read or written.
        """
        results: list[_Block] = []
        changed: list[tuple[Path, str]] = []
        for path in self._files:
            text, blocks = self._process(graph, path)
            results.extend(blocks)
            if any(not block.in_step for block in blocks):
                changed.append((path, text))

        problems = [f"{b.source}: {b.problem}" for b in results if b.problem]
        if problems:
            raise ValueError("\n".join(problems))
        if not dry_run:
            for path, text in changed:
                _replace(path, text)
        return {f"{b.source} {b.name}": not b.in_step for b in results}

    def verify(self, graph: EpistemicGraphPort) -> list[Finding]:
        """Report the blocks that are not in step with the graph.

        Args:
            graph: The epistemic graph to check against.

        Returns:
            list[Finding]: One WARNING per block that is out of date or
                cannot be rendered.
        """
        findings = []
        for path in self._files:
            _, blocks = self._process(graph, path)
            findings.extend(
                Finding(
                    Severity.WARNING, block.source,
                    block.problem or f"Block {block.name!r} is out of date",
                )
                for block in blocks if not block.in_step
            )
        return findings

    def _process(self, graph: EpistemicGraphPort, path: Path) -> tuple[str, list[_Block]]:
        """Return a document as it ought to be, and the blocks found in it."""
        name = path.relative_to(self._root) if path.is_relative_to(self._root) else path
        # Decoding by hand, because reading as text would change line endings.
        try:
            lines = path.read_bytes().decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError as exc:
            raise ValueError(f"{name} is not UTF-8 text: {exc}") from exc
        output: list[str] = []
        blocks: list[_Block] = []
        fence = ""
        position = 0
        while position < len(lines):
            line = lines[position]
            position += 1
            output.append(line)

            mark = _FENCE.match(line)
            if mark and not fence:
                fence = mark[1]
            elif mark and mark[1].startswith(fence):
                fence = ""
            begin = None if fence else _BEGIN.fullmatch(line)
            if begin is None:
                continue

            source = f"{name}:{position}"
            end = next(
                (n for n in range(position, len(lines)) if _END.fullmatch(lines[n])), None
            )
            following = next(
                (n for n in range(position, len(lines)) if _BEGIN.fullmatch(lines[n])), len(lines)
            )
            if end is None or following < end:
                blocks.append(_Block(source, begin[1], problem="Block has no '<!-- /episteme -->'"))
                continue
            current = lines[position:end]
            try:
                content = self._render_block(graph, begin[1])
            except ValueError as exc:
                blocks.append(_Block(source, begin[1], problem=f"Cannot fill the block: {exc}"))
                output.extend(current)
            else:
                newline = "\r\n" if line.endswith("\r\n") else "\n"
                # Blank lines around it, or a table would not be read as one.
                wanted = [text + newline for text in ["", *content.split("\n"), ""]]
                blocks.append(_Block(source, begin[1], in_step=current == wanted))
                output.extend(wanted)
            position = end
        return "".join(output), blocks


def _replace(path: Path, text: str) -> None:
    """Replace a document in one step, so that a crash cannot damage it."""
    path = path.resolve()
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(text.encode("utf-8"))
    shutil.copymode(path, temporary)
    os.replace(temporary, path)


__all__ = ["MarkdownProseSync"]
