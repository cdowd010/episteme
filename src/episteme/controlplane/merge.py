"""Combining two versions of a graph that went separate ways, as after a git merge.

A three-way merge on the meaning of the data rather than on lines of text. It
compares both versions with the one they have in common:

- What only one side changed is taken from that side.
- Lists, such as tags or links to other entities, take the additions and
  removals of both.
- An entity that one side removed is kept if the other changed or refers to it.
- Two entities registered separately under the same ID are both kept. The one
  from the second side gets another ID.

What is left are fields that both sides gave a different value. Someone has to
decide about those.

Pure functions, on graphs as plain data (see ``epistemic/history.py``).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Literal, get_origin, get_type_hints

from ..epistemic.codec import (
    COLLECTIONS,
    build_entity,
    get_entity_class,
    managed_fields,
    reference_fields,
)
from ..epistemic.evidence import changed_terms, evidence_ref
from ..epistemic.links import BACKLINKS
from ..epistemic.history import Fields, State, build_graph, graph_state, same

Side = Literal["ours", "theirs"]


@dataclass(frozen=True)
class MergeConflict:
    """A field that both sides changed, to different values.

    Attributes:
        entity: ``"<resource>/<id>"``.
        field: Name of the field.
        ours: Its value on the first side.
        theirs: Its value on the second side.
    """

    entity: str
    field: str
    ours: object
    theirs: object


@dataclass
class Merged:
    """The outcome of a merge.

    Attributes:
        state: The combined graph. Where there is a conflict, it has the value
            of the preferred side, or of the first if there is no preference.
        conflicts: Fields both sides changed differently.
        renamed: New ID by ``"<resource>/<old id>"``, for entities of the
            second side whose ID was taken on the first.
        kept: Entities that one side removed and that are kept nonetheless.
    """

    state: State
    conflicts: list[MergeConflict] = field(default_factory=list)
    renamed: dict[str, str] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)


def merge_states(
    base: State, ours: State, theirs: State, *, prefer: Side | None = None
) -> Merged:
    """Combine two versions of a graph.

    Args:
        base: The version they have in common.
        ours: One side. Its IDs are left alone.
        theirs: The other side.
        prefer: Which side to follow where both changed the same field.

    Returns:
        Merged: The combined version, and what had to be decided for it.
    """
    renamed = _taken_ids(base, ours, theirs)
    theirs = _rename(theirs, renamed)
    merged = Merged({}, renamed=renamed)
    for key in dict.fromkeys([*ours, *theirs, *base]):
        fields = _merge_entity(
            key, base.get(key), ours.get(key), theirs.get(key), merged, prefer or "ours"
        )
        if fields is not None:
            merged.state[key] = fields
    _put_back_what_is_used(merged, ours, theirs)
    _restore_backlinks(merged.state)
    merged.state = graph_state(build_graph(merged.state))
    return merged


# ── Entities and fields ───────────────────────────────────────────


def _merge_entity(
    key: str,
    base: Fields | None,
    ours: Fields | None,
    theirs: Fields | None,
    merged: Merged,
    preferred: Side,
) -> Fields | None:
    if ours is None or theirs is None:
        remaining = ours or theirs
        if base is None:
            return remaining    # registered on one side
        if remaining is None or same(_own(key, remaining), _own(key, base)):
            return None         # removed, and nothing speaks against it
        merged.kept.append(key)
        return remaining
    base = base or {}
    combined: Fields = {}
    for name in dict.fromkeys([*ours, *theirs]):
        was, one, other = base.get(name), ours.get(name), theirs.get(name)
        if same(one, other) or same(other, was):
            value = one
        elif same(one, was):
            value = other
        elif name in _set_fields(key):
            value = _merge_lists(was or [], one or [], other or [])
        else:
            value = one if preferred == "ours" else other
            if name not in managed_fields(_resource(key)):
                merged.conflicts.append(MergeConflict(key, name, one, other))
        if value is not None:
            combined[name] = value
    if _resource(key) == "prediction":
        _keep_earlier_terms(combined, theirs)
    return combined


def _keep_earlier_terms(combined: Fields, theirs: Fields) -> None:
    """Keep it visible that one side had evidence before the other changed the claim."""
    if "terms_at_evidence" in combined and "terms_at_evidence" in theirs:
        if not changed_terms(build_entity("prediction", combined)):
            combined["terms_at_evidence"] = theirs["terms_at_evidence"]


def _merge_lists(base: list, ours: list, theirs: list) -> list:
    """Apply what each side added and removed. The order does not matter."""
    return [
        item for item in dict.fromkeys([*ours, *theirs])
        if item not in base or (item in ours and item in theirs)
    ]


def _put_back_what_is_used(merged: Merged, ours: State, theirs: State) -> None:
    """Bring back removed entities that something still refers to."""
    waiting = list(merged.state.items())
    while waiting:
        key, fields = waiting.pop()
        for name, target in _forward_references(_resource(key)).items():
            for identifier in _ids(fields.get(name)):
                missing = f"{target}/{identifier}"
                if missing in merged.state:
                    continue
                found = ours.get(missing) or theirs.get(missing)
                if found is not None:
                    merged.state[missing] = found
                    merged.kept.append(missing)
                    waiting.append((missing, found))


def _restore_backlinks(state: State) -> None:
    """Derive every reverse link from the links it reverses."""
    for owner, forward, target, backward in BACKLINKS:
        found: dict[str, list[str]] = {}
        for key, fields in state.items():
            if _resource(key) == owner:
                for identifier in _ids(fields.get(forward)):
                    found.setdefault(f"{target}/{identifier}", []).append(_id(key))
        for key, fields in state.items():
            if _resource(key) == target:
                state[key] = {**fields, backward: found.get(key)}
    for key, fields in state.items():
        if "withdrawn_observations" in fields:
            gone = set(fields["withdrawn_observations"]) - _ids(fields.get("observations"))
            state[key] = {**fields, "withdrawn_observations": sorted(gone)}


# ── IDs that were used twice ──────────────────────────────────────


def _taken_ids(base: State, ours: State, theirs: State) -> dict[str, str]:
    """Find new IDs for entities both sides registered differently."""
    names: dict[str, str] = {}
    for key, fields in theirs.items():
        if key in base or key not in ours or same(_own(key, fields), _own(key, ours[key])):
            continue
        number = 2
        while f"{key}-{number}" in ours or f"{key}-{number}" in theirs:
            number += 1
        names[key] = f"{_id(key)}-{number}"
    return names


def _rename(state: State, names: dict[str, str]) -> State:
    """Give entities their new IDs, and update everything that refers to them."""
    if not names:
        return state

    def current(resource: str) -> Callable[[str], str]:
        return lambda identifier: names.get(f"{resource}/{identifier}", identifier)

    result: State = {}
    for key, fields in state.items():
        resource = _resource(key)
        fields = {**fields, "id": names.get(key, fields["id"])}
        links = reference_fields(resource)
        if resource == "prediction":
            links = {**links, "withdrawn_observations": "observation"}
        for holder in (fields, fields.get("terms_at_evidence")):
            if holder is None:
                continue
            updated = {
                name: _map_ids(holder[name], current(target))
                for name, target in links.items() if name in holder
            }
            if holder is fields:
                fields = {**fields, **updated}
            else:
                fields["terms_at_evidence"] = {**holder, **updated}
        if fields.get("grounds"):
            fields["grounds"] = {
                current("hypothesis")(hid): {
                    **then, "assumptions": _map_ids(then["assumptions"], current("assumption")),
                } for hid, then in fields["grounds"].items()
            }
        if resource == "acceptance":
            fields["source"] = _rename_source(fields["source"], names)
        rationale = fields.get("adjudication_rationale")
        if rationale:
            refs = [_rename_evidence(ref, state, names) for ref in rationale["evidence_refs"]]
            fields["adjudication_rationale"] = {**rationale, "evidence_refs": refs}
        result[f"{resource}/{fields['id']}"] = fields
    return result


def _rename_source(source: str, names: dict[str, str]) -> str:
    """Keep an acceptance from applying to another entity of the same ID."""
    collection, separator, identifier = source.partition("/")
    for resource, name in COLLECTIONS.items():
        if name == collection:
            identifier = names.get(f"{resource}/{identifier}", identifier)
    return f"{collection}{separator}{identifier}"


def _rename_evidence(ref: str, state: State, names: dict[str, str]) -> str:
    """Point a citation at the new ID, without hiding that evidence was edited."""
    identifier, separator, rest = ref.partition("@")
    for resource in ("observation", "analysis"):
        key = f"{resource}/{identifier}"
        if key in names:
            cited = build_entity(resource, state[key])
            if evidence_ref(cited) == ref:
                return evidence_ref(replace(cited, id=names[key]))
            return f"{names[key]}{separator}{rest}"
    return ref


def _map_ids(value: object, current: Callable[[str], str]) -> object:
    if isinstance(value, str):
        return current(value)
    if isinstance(value, dict):
        return {current(identifier): content for identifier, content in value.items()}
    return value and [current(identifier) for identifier in value]


# ── Private helpers ───────────────────────────────────────────────


def _resource(key: str) -> str:
    return key.partition("/")[0]


def _id(key: str) -> str:
    return key.partition("/")[2]


def _ids(value: object) -> set[str]:
    return {value} if isinstance(value, str) else set(value or ())


def _own(key: str, fields: Fields) -> Fields:
    """Return the fields that the graph does not maintain by itself."""
    managed = set(managed_fields(_resource(key))) - {"by"}      # who gave a review is part of it
    return {name: value for name, value in fields.items() if name not in managed}


def _forward_references(resource: str) -> dict[str, str]:
    managed = managed_fields(resource)
    return {n: target for n, target in reference_fields(resource).items() if n not in managed}


def _set_fields(key: str) -> set[str]:
    hints = get_type_hints(get_entity_class(_resource(key)))
    return {name for name, hint in hints.items() if get_origin(hint) is set}


__all__ = ["MergeConflict", "Merged", "Side", "merge_states"]
