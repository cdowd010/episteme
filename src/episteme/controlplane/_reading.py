"""Finding records in a graph, and changes in its log.

What the gateway answers questions with. Nothing here changes anything.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from datetime import date, datetime, timezone
from itertools import islice
import json

from ._gateway_catalog import RESOURCE_SPECS, spec_of
from ._gateway_results import GatewayResult, Rejected
from ..epistemic.codec import entity_id_type, entity_to_dict, get_entity_class, reference_fields
from ..epistemic.history import visible_changes
from ..epistemic.links import forward_fields, outgoing
from ..epistemic.overview import LISTS, overview_of
from ..epistemic.ports import EpistemicGraphPort, TransactionLog

_COUNTED = 200
"""How many matches to count beyond those that were asked for."""

_REMEMBERED = 5000
"""How many of someone's latest changes say what they have worked on."""

_CAUGHT_UP = 1000
"""How many of the latest changes to go through for what concerns someone."""


def require_entity(graph: EpistemicGraphPort, resource: str, identifier: object) -> object:
    """Find an entity by resource key and ID.

    Raises:
        Rejected: If the resource is unknown or the entity is absent.
    """
    try:
        spec = spec_of(resource)
    except KeyError as exc:
        raise Rejected(exc.args[0]) from exc
    entity = (
        getattr(graph, spec.collection_attr).get(entity_id_type(resource)(identifier))
        if isinstance(identifier, str) else None
    )
    if entity is None:
        raise Rejected(f"{resource} {identifier!r} not found")
    return entity


def on_list(graph: EpistemicGraphPort, resource: str, name: str) -> list[str]:
    """Return the IDs of what is on one of the lists that say where a project stands.

    Args:
        graph: The graph.
        resource: Canonical resource key.
        name: Name of the list, such as ``"awaiting_review"`` (see
            ``overview.LISTS``).

    Raises:
        Rejected: If there is no such list of this resource.
    """
    names = [each for each, check in LISTS.items() if next(iter(check.reads)) == resource]
    if name not in names:
        raise Rejected(
            f"There is no section {name!r} with {resource}"
            + (f" (use one of {', '.join(names)})" if names else "")
        )
    return [note.about for note in overview_of(graph).first(name)]


def matching(
    graph: EpistemicGraphPort, resource: str, filters: Mapping[str, object],
    among: Iterable[str] | None = None,
) -> Iterator[dict[str, object]]:
    """Yield the entities of a kind that match all filters, serialized, by ID.

    A list matches if it holds the value, or every value if the filter is a
    list itself. A mapping matches if it holds everything the filter does.
    Anything else has to be equal.

    Args:
        graph: The graph.
        resource: Canonical resource key.
        filters: Normalized field-value pairs. The fields have to exist.
        among: Only these IDs, in this order.
    """
    collection = getattr(graph, RESOURCE_SPECS[resource].collection_attr)
    for identifier in _candidates(graph, resource, filters) if among is None else among:
        item = entity_to_dict(collection[identifier])
        if all(_matches(item.get(name), wanted) for name, wanted in filters.items()):
            yield item


def require_fields(resource: str, names: Iterable[str], purpose: str) -> None:
    """Refuse the names of fields that a kind of entity does not have.

    Raises:
        Rejected: Naming them, and the fields there are.
    """
    known = get_entity_class(resource).__dataclass_fields__
    unknown = sorted(set(names) - set(known))
    if unknown:
        raise Rejected(
            f"Cannot {purpose} {resource} by {unknown}: no such field (it has {', '.join(known)})"
        )


def _candidates(
    graph: EpistemicGraphPort, resource: str, filters: Mapping[str, object]
) -> Iterable[str]:
    """Return the IDs of the entities that may match some filters, in order."""
    collection = getattr(graph, RESOURCE_SPECS[resource].collection_attr)
    links = forward_fields(resource)
    pieces = []
    for name, wanted in filters.items():
        for value in wanted if isinstance(wanted, list) else [wanted]:
            if isinstance(value, str) and name in links:
                linked = collection.referrers((links[name], value))
                return sorted(identifier for identifier, field in linked if field == name)
            if isinstance(value, str) and name not in reference_fields(resource):
                pieces.append(json.dumps(value))
    return collection.likely(pieces)


def _matches(actual: object, expected: object) -> bool:
    if isinstance(actual, list):
        wanted = expected if isinstance(expected, list) else [expected]
        return all(value in actual for value in wanted)
    if isinstance(actual, dict):
        return isinstance(expected, dict) and all(
            actual.get(key) == value for key, value in expected.items()
        )
    return actual == expected


def some(
    matches: Iterable[object], message: str, limit: int | None, offset: int = 0,
    total: int | None = None,
) -> GatewayResult:
    """Return some of the matches, and how many there are.

    Args:
        matches: The matches. Not all are looked at if there are many more.
        message: What to say, with ``{}`` for how many there are.
        limit: At most this many. ``None`` for all.
        offset: How many to skip.
        total: How many there are, if that is known.
    """
    items, count, more = [], 0, False
    for match in matches:
        if limit is not None and count >= offset + limit:
            if total is not None:
                break
            if count == offset + limit + _COUNTED:
                more = True
                break
        elif count >= offset:
            items.append(match)
        count += 1
    if total is not None:
        count = total
    return GatewayResult(
        "ok", False, message.format(f"more than {count}" if more else count),
        data={"items": items, "count": count, **({"more": True} if more else {})},
    )


def told(
    entry: Mapping[str, object], resource: str | None, identifier: str | None
) -> list[dict[str, object]]:
    """Return what a log entry says about the entities asked for.

    Without an ID, that is one item for what the operation was about. With
    one, it is an item if that entity was affected in any way.
    """
    changes = entry.get("changes") or {}
    about = f"{entry['resource_type']}/{entry['identifier']}"
    wanted = [about]
    if identifier is not None:
        wanted = [key for key in {about: None, **changes} if key.partition("/")[2] == identifier]
    items = []
    for key in wanted:
        kind = key.partition("/")[0]
        if resource is not None and kind != resource:
            continue
        visible = visible_changes(key, changes[key]) if key in changes else {}
        if key == about and entry["operation"].startswith("review_"):
            for other, change in changes.items():
                if other.startswith("review/"):
                    visible |= {"review": (None, other.partition("/")[2])}
                    visible |= visible_changes(other, change)
        if key != about and not visible:
            continue    # only its links to other entities were kept up
        items.append({
            "when": entry["timestamp"],
            "who": entry.get("agent_id"),
            "operation": entry["operation"],
            "resource": entry["resource_type"],
            "id": entry["identifier"],
            **({"reason": entry["reason"]} if entry.get("reason") else {}),
            "changes": {name: list(pair) for name, pair in visible.items()},
            "transaction_id": entry["transaction_id"],
        })
    return items


def moment(since: date | str) -> str:
    """Return a date or a time as the beginning of the log's timestamps from then on.

    Raises:
        Rejected: If it is neither.
    """
    text = str(since)
    try:
        if len(text) == 10:
            return date.fromisoformat(text).isoformat()
        return datetime.fromisoformat(text).astimezone(timezone.utc).isoformat()
    except ValueError:
        raise Rejected(
            f"{text!r} is not a date (YYYY-MM-DD) or a time (YYYY-MM-DDTHH:MM)"
        ) from None


def worked_on(log: TransactionLog, someone: str) -> frozenset[str]:
    """Return what someone has worked on, as ``"<resource>/<id>"``, the reviews they gave included."""
    entries = (entry for entry in log.latest(None, someone) if entry.get("agent_id") == someone)
    return frozenset(
        f"{entry['resource_type']}/{entry['identifier']}" for entry in islice(entries, _REMEMBERED)
    )


def news(
    log: TransactionLog, graph: EpistemicGraphPort, someone: str, known: frozenset[str],
    since: str | None = None,
) -> Iterator[dict[str, object]]:
    """Yield what others have done lately to what someone has worked on, latest first.

    Args:
        log: The log.
        graph: The graph as it is now.
        someone: Whom it is for.
        known: What they have worked on.
        since: From when on (see ``moment``). By default, since their own
            last change.

    Yields:
        dict[str, object]: A change as ``told`` gives it, with the IDs of
            what it ``concerns``: the entity itself, one that it links to, or
            one that it altered along the way.
    """
    if not known:
        return
    for entry in islice(log.latest(), _CAUGHT_UP):
        if since is not None and str(entry["timestamp"]) < since:
            return
        if entry.get("agent_id") == someone:
            if since is None:
                return
            continue
        resource, identifier = entry["resource_type"], entry["identifier"]
        spec = RESOURCE_SPECS.get(resource)
        entity = getattr(graph, spec.collection_attr).get(identifier) if spec else None
        concerned = {f"{resource}/{identifier}", *(entry.get("changes") or {})}
        if entity is not None:
            concerned |= {f"{kind}/{other}" for _, kind, other in outgoing(resource, entity)}
        if concerned & known:
            ids = sorted(key.partition("/")[2] for key in concerned & known)
            yield from ({**item, "concerns": ids} for item in told(entry, None, None))


__all__ = [
    "matching", "moment", "news", "on_list", "require_entity", "require_fields", "some", "told",
    "worked_on",
]
