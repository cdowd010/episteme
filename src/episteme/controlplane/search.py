"""Finding entities by the words in them."""
from __future__ import annotations

from collections.abc import Iterator

from ._gateway_catalog import RESOURCE_SPECS
from ..epistemic.codec import entity_to_dict, written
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
    for kind in RESOURCE_SPECS if resource is None else (resource,):
        entities = getattr(graph, RESOURCE_SPECS[kind].collection_attr)
        for identifier in entities.saying(words) if words else ():
            item = entity_to_dict(entities[identifier])
            texts = written(kind, item)
            everything = "\n".join(texts.values()).lower()
            if all(word in everything for word in words):
                name = next(n for n, value in texts.items() if words[0] in value.lower())
                yield {
                    "resource": kind, "id": identifier,
                    **({"status": item["status"]} if "status" in item else {}),
                    "field": name, "text": _excerpt(texts[name], words[0]),
                }


def _excerpt(text: str, word: str) -> str:
    """Return the part of a text around a word, on one line."""
    at = text.lower().find(word)
    start, end = max(0, at - _AROUND), at + len(word) + _AROUND
    part = " ".join(text[start:end].split())
    return f"{'…' if start else ''}{part}{'…' if end < len(text) else ''}"


__all__ = ["search"]
