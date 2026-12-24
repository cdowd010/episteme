"""Finding entities by the words in them."""
from __future__ import annotations

from collections.abc import Iterator
import json

from ._gateway_catalog import RESOURCE_SPECS
from ..epistemic.codec import entity_to_dict, managed_fields, reference_fields
from ..epistemic.ports import EpistemicGraphPort

_AROUND = 60
"""How many characters to show on either side of what was found."""


def search(
    graph: EpistemicGraphPort, text: str, resource: str | None = None
) -> Iterator[dict[str, object]]:
    """Find the entities that contain every word of a text.

    Upper and lower case are the same, and a word may be part of a longer one.
    References to other entities are not searched, only what was written.

    Args:
        graph: The graph.
        text: The words to look for, in any order.
        resource: Only this kind of entity.

    Yields:
        dict[str, object]: ``resource``, ``id``, and ``status`` if there is
            one, then the ``field`` that has the first word, and the ``text``
            around it. Ordered by kind and ID.
    """
    words = text.lower().split()
    pieces = [_surest(word) for word in words]
    for kind in RESOURCE_SPECS if resource is None else (resource,):
        entities = getattr(graph, RESOURCE_SPECS[kind].collection_attr)
        for identifier in entities.likely(pieces) if words else ():
            item = entity_to_dict(entities[identifier])
            written = dict(_written(kind, item))
            everything = "\n".join(written.values()).lower()
            if all(word in everything for word in words):
                name = next(n for n, value in written.items() if words[0] in value.lower())
                yield {
                    "resource": kind, "id": identifier,
                    **({"status": item["status"]} if "status" in item else {}),
                    "field": name, "text": _excerpt(written[name], words[0]),
                }


def _surest(word: str) -> str:
    """Return the longest part of a word that is sure to look the same in JSON.

    That writes letters such as "é" as codes, which differ between upper and
    lower case.
    """
    alike = "".join(c if c.isascii() or c.lower() == c.upper() else " " for c in word)
    return json.dumps(max(alike.split(" "), key=len))[1:-1]


def _written(resource: str, item: dict[str, object]) -> Iterator[tuple[str, str]]:
    """Return the text in an entity by field name."""
    skipped = {*managed_fields(resource), *reference_fields(resource), "status"}
    for name, value in item.items():
        if name in skipped:
            continue
        if isinstance(value, dict):
            value = value.get("text")    # an adjudication rationale
        if isinstance(value, list):
            value = "\n".join(entry for entry in value if isinstance(entry, str))
        if isinstance(value, str):
            yield name, value


def _excerpt(text: str, word: str) -> str:
    """Return the part of a text around a word, on one line."""
    at = text.lower().find(word)
    start, end = max(0, at - _AROUND), at + len(word) + _AROUND
    part = " ".join(text[start:end].split())
    return f"{'…' if start else ''}{part}{'…' if end < len(text) else ''}"


__all__ = ["search"]
