"""What an agent has seen of the record, so that it does not undo what it has not.

An agent reads an entry, thinks for minutes, and then sets a field. If someone
else has written to that field in between, or the agent never looked, setting
it would discard what they wrote without either of them knowing.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import MISSING, fields
from functools import lru_cache

from ._gateway_catalog import RESOURCE_SPECS
from ._gateway_results import Mutation
from ..epistemic.codec import content_hash, entity_to_dict, get_entity_class, serialize_value
from ..epistemic.ports import EpistemicGraphPort

_KEPT = 50_000
"""How many values are remembered. Those from the longest ago are forgotten first."""


class Seen:
    """The values an agent has been shown or has written itself, by entity and field."""

    def __init__(self) -> None:
        self._values: dict[tuple[str, str, str], str] = {}

    def note(
        self, resource: str, item: Mapping[str, object], names: Iterable[str] | None = None
    ) -> None:
        """Take note that the agent knows the values of an entity's fields.

        Args:
            resource: The entity's resource key.
            item: The entity's fields, its ``id`` among them.
            names: Which of the fields. All of them by default.
        """
        for name in item if names is None else names:
            if name in item:
                key = (resource, str(item["id"]), name)
                self._values.pop(key, None)
                self._values[key] = content_hash(item[name])
        while len(self._values) > _KEPT:
            self._values.pop(next(iter(self._values)))

    def wrote(self, mutation: Mutation, entity: Mapping[str, object]) -> None:
        """Take note of what the agent has written itself.

        Args:
            mutation: What was done.
            entity: The entity it made or changed, serialized.
        """
        if mutation.verb == "review":
            self.note("review", entity)
        elif mutation.verb == "register":
            self.note(mutation.resource, entity)
        elif mutation.verb in ("set", "transition"):
            self.note(mutation.resource, entity, set(mutation.payload))

    def overlooked(
        self, graph: EpistemicGraphPort, mutations: Iterable[Mutation]
    ) -> dict[tuple[str, str], dict[str, object]]:
        """Return what mutations would replace that the agent has not seen.

        Args:
            graph: The graph as it is.
            mutations: What the agent wants to do.

        Returns:
            dict[tuple[str, str], dict[str, object]]: The present values by
                field, by resource and ID. Fields that hold nothing or their
                default are left out, and so are lists that would only be
                added to.
        """
        found: dict[tuple[str, str], dict[str, object]] = {}
        for mutation in mutations:
            if mutation.verb not in ("set", "transition") or mutation.resource not in RESOURCE_SPECS:
                continue
            collection = getattr(graph, RESOURCE_SPECS[mutation.resource].collection_attr)
            entity = collection.get(mutation.identifier)
            if entity is None or not isinstance(mutation.payload, Mapping):
                continue
            current = entity_to_dict(entity)
            untouched = _defaults(mutation.resource)
            for name, value in mutation.payload.items():
                present = current.get(name)
                if (
                    present in (None, "", [], {}) or present == untouched.get(name)
                    or present == value
                    or isinstance(present, list) and _within(present, value)
                    or self._values.get((mutation.resource, entity.id, name))
                    == content_hash(present)
                ):
                    continue
                found.setdefault((mutation.resource, entity.id), {})[name] = present
        return found


def _within(present: list, value: object) -> bool:
    return isinstance(value, (list, tuple, set)) and all(item in value for item in present)


@lru_cache(maxsize=None)
def _defaults(resource: str) -> Mapping[str, object]:
    """Return what fields hold when nobody has written to them."""
    return {
        f.name: serialize_value(f.default)
        for f in fields(get_entity_class(resource)) if f.default is not MISSING
    }


__all__ = ["Seen"]
