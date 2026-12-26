"""Finding entities by the words in them."""
from __future__ import annotations

from collections.abc import Callable, Iterator
import re

from ._gateway_catalog import RESOURCE_SPECS
from ..epistemic.codec import entity_to_dict, written
from ..epistemic.ports import EpistemicGraphPort

_AROUND = 60
"""How many characters to show on either side of what was found."""

_SHORT = 2
"""How many letters a word may have to count only when it stands alone.

That is for the Latin alphabet: in Chinese, two characters say a lot.
"""


def search(
    graph: EpistemicGraphPort, text: str, resource: str | None = None
) -> Iterator[dict[str, object]]:
    """Find the entities that contain every word of a text.

    Upper and lower case are the same, and a word may be part of a longer one,
    unless it is so short that it is part of most: ``Ta`` does not find "data".
    References to other entities are not searched, only what was written.

    Args:
        graph: The graph.
        text: The words to look for, in any order.
        resource: Only this kind of entity.

    Yields:
        dict[str, object]: ``resource``, ``id``, and ``status`` if there is
            one, then the ``field`` that has the first word, and the ``text``
            around it. If that is only the ID, the beginning of what it says.
            Ordered by kind and ID.
    """
    words = text.lower().split()
    found_in = [_finder(word) for word in words]
    for kind in RESOURCE_SPECS if resource is None else (resource,):
        entities = getattr(graph, RESOURCE_SPECS[kind].collection_attr)
        for identifier in entities.saying(words) if words else ():
            item = entity_to_dict(entities[identifier])
            texts = written(kind, item)
            everything = "\n".join(texts.values()).lower()
            if all(finds(everything) for finds in found_in):
                name = next((
                    n for n, value in texts.items() if n != "id" and found_in[0](value.lower())
                ), "id")
                yield {
                    "resource": kind, "id": identifier,
                    **({"status": item["status"]} if "status" in item else {}),
                    "field": name,
                    "text": _excerpt(texts[name], found_in[0]) if name != "id"
                    else _beginning(texts.get(RESOURCE_SPECS[kind].brief[0], identifier)),
                }


def _finder(word: str) -> Callable[[str], re.Match | None]:
    """Return what looks for a word in a text."""
    alone = len(word) <= _SHORT and word.isascii() and word.isalnum()
    whole = r"(?<!\w){}(?!\w)" if alone else "{}"
    return re.compile(whole.format(re.escape(word))).search


def _excerpt(text: str, finds: Callable[[str], re.Match | None]) -> str:
    """Return the part of a text around what is found in it, on one line."""
    found = finds(text.lower())
    start, end = max(0, found.start() - _AROUND), found.end() + _AROUND
    part = " ".join(text[start:end].split())
    return f"{'…' if start else ''}{part}{'…' if end < len(text) else ''}"


def _beginning(text: str) -> str:
    """Return as much of a text as an excerpt has, on one line."""
    part = " ".join(text[:2 * _AROUND].split())
    return part if len(text) <= 2 * _AROUND else f"{part}…"


__all__ = ["search"]
