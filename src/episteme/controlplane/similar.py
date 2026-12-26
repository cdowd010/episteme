"""Entries that say much the same as a new one.

Agents that work side by side come up with the same hypothesis in other words,
and then split the evidence between the two. Whoever registers something gets
to see what comes closest to it, and can tell better than any measure whether
it is the same.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from math import log
import re

from ._gateway_catalog import RESOURCE_SPECS
from ..epistemic.codec import entity_to_dict
from ..epistemic.naming import plain_words
from ..epistemic.ports import EpistemicGraphPort

_ENOUGH = {
    "hypothesis": 0.2, "assumption": 0.2, "objective": 0.25, "dead_end": 0.25, "discovery": 0.25,
    "prediction": 0.9,
}
"""How much two entries have to have in common to be worth showing, from 0 to 1.

Found by going through records that several agents had made. Predictions of one
kind of measurement are bound to use the same words, so only those that say
nearly the same are shown.
"""

_STEM = 6
"""How many letters of a word count, so that its endings do not."""

_LOOKED_AT = 500
"""How many of a large record's entries are compared with a new one."""

_STARTS = 8


def similar(
    graph: EpistemicGraphPort,
    resource: str,
    fields: Mapping[str, object],
    *,
    most: int = 2,
    besides: frozenset[str] = frozenset(),
) -> list[dict[str, object]]:
    """Find the entries that come closest to a new one, if any are close.

    In a small record, it is compared with all of its kind. In a large one,
    with those added or changed lately, which is what others are at work on,
    and those whose IDs begin with one of its words.

    Args:
        graph: The graph.
        resource: What kind of entity it is.
        fields: Its fields.
        most: At most this many.
        besides: IDs to leave out.

    Returns:
        list[dict[str, object]]: ``id``, ``text`` and ``status`` of each, the
            closest first. Not those that it names itself, such as what it
            supersedes, nor those that were superseded.
    """
    name = RESOURCE_SPECS[resource].brief[0]
    own = _telling(fields.get(name))
    if resource not in _ENOUGH or len(own) < 2:
        return []
    entities = getattr(graph, RESOURCE_SPECS[resource].collection_attr)
    prefix = RESOURCE_SPECS[resource].id_prefix
    starts = [f"{prefix}-{word}" for word in sorted(own, key=len, reverse=True) if word.isalpha()]
    known = {*besides, fields.get("id"), *_named_by(fields)}
    others = {
        identifier: getattr(entities[identifier], name)
        for identifier in entities.near(starts[:_STARTS], _LOOKED_AT) if identifier not in known
    }
    words = {identifier: _telling(text) for identifier, text in others.items()}
    common = Counter(word for found in (own, *words.values()) for word in found)
    weight = {word: log(1 + (len(words) + 1) / number) for word, number in common.items()}

    def shared(theirs: set[str]) -> float:
        return sum(map(weight.get, own & theirs)) / sum(map(weight.get, own | theirs))

    close = sorted(
        (-share, identifier) for identifier, theirs in words.items()
        if len(own & theirs) > 1 and (share := shared(theirs)) >= _ENOUGH[resource]
    )
    found = []
    for _, identifier in close:
        status = entity_to_dict(entities[identifier]).get("status")
        if status != "superseded" and len(found) < most:
            found.append({
                "id": identifier, "text": others[identifier],
                **({"status": status} if status else {}),
            })
    return found


def _telling(text: object) -> set[str]:
    """Return the beginnings of the words that say what a text is about."""
    if not isinstance(text, str):
        return set()
    return {word[:_STEM] for word in plain_words(text)} | set(re.findall(r"\d+(?:\.\d+)?", text))


def _named_by(fields: Mapping[str, object]) -> set[str]:
    """Return the IDs an entry gives itself, which whoever wrote it knows about."""
    named: set[str] = set()
    for name in ("supersedes", "superseded_by", "depends_on"):
        value = fields.get(name) or ()
        named |= {value} if isinstance(value, str) else set(value)
    return named


__all__ = ["similar"]
