"""Self-description of the resources and queries the gateway accepts.

Derived from the model dataclasses and the gateway catalogs, so it cannot
drift from them. Meant for consumers that have no other way to find out what
may be written, AI agents above all.
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import MISSING, fields, is_dataclass
from datetime import date
from enum import Enum
from inspect import getdoc
import re
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from ._gateway_catalog import QUERY_SPECS, RESOURCE_SPECS
from ..epistemic.codec import (
    get_entity_class, has_no_default, reference_fields, serialize_value,
)
from ..epistemic.types import (
    ASSUMPTION_TRANSITIONS,
    DEAD_END_TRANSITIONS,
    DISCOVERY_TRANSITIONS,
    EXPERIMENT_TRANSITIONS,
    HYPOTHESIS_TRANSITIONS,
    OBJECTIVE_TRANSITIONS,
    OBSERVATION_TRANSITIONS,
    PREDICTION_TRANSITIONS,
    REVIEW_TRANSITIONS,
)

_TRANSITIONS = {
    "hypothesis": HYPOTHESIS_TRANSITIONS,
    "assumption": ASSUMPTION_TRANSITIONS,
    "prediction": PREDICTION_TRANSITIONS,
    "observation": OBSERVATION_TRANSITIONS,
    "objective": OBJECTIVE_TRANSITIONS,
    "discovery": DISCOVERY_TRANSITIONS,
    "dead_end": DEAD_END_TRANSITIONS,
    "experiment": EXPERIMENT_TRANSITIONS,
    "review": REVIEW_TRANSITIONS,
}


_ATTRIBUTE = re.compile(r" {4}(\w+): +(.*)")


def describe_resource(
    resource: str, required: Collection[str] = (), *, full: bool = True
) -> dict[str, object]:
    """Describe one resource type.

    Args:
        resource: Canonical resource key.
        required: Fields that have to be given although they have a default.
        full: Describe every field. Otherwise, those that few entities need, or
            that cannot be written, are only named.

    Returns:
        dict[str, object]: ``summary``, ``fields`` (each with its
            ``description`` and ``type``, and where they apply ``required``,
            ``choices``, ``default``, ``refers_to``, and ``managed_by`` for
            fields that cannot be written), and ``transitions`` if the
            resource has a lifecycle. Unless ``full``, also ``rarely_needed``
            and ``filled_in_for_you``, with the names of the other fields.
    """
    cls = get_entity_class(resource)
    described = _describe_fields(cls, reference_fields(resource), required)
    description: dict[str, object] = {
        "resource": resource,
        "summary": (getdoc(cls) or "").partition("\n")[0],
        "fields": described,
    }
    if not full:
        rare = [name for name in described if name in RESOURCE_SPECS[resource].rare]
        kept = [name for name, info in described.items() if "managed_by" in info]
        for title, names in (("rarely_needed", rare), ("filled_in_for_you", kept)):
            for name in names:
                del described[name]
            if names:
                description[title] = names
    if resource in _TRANSITIONS:
        description["transitions"] = {
            status.value: sorted(target.value for target in targets)
            for status, targets in _TRANSITIONS[resource].items()
        }
    return description


def describe_resources() -> dict[str, str]:
    """Return what each resource is for, in one sentence."""
    return {
        resource: (getdoc(get_entity_class(resource)) or "").partition("\n")[0]
        for resource in sorted(RESOURCE_SPECS)
    }


def describe_queries() -> dict[str, dict[str, str]]:
    """Describe the named queries.

    Returns:
        dict[str, dict[str, str]]: For each query, the resource whose ID it
            ``takes``, as the parameter of that name, and what it ``answers``.
    """
    return {
        name: {"takes": spec.takes, "answers": spec.answers} for name, spec in QUERY_SPECS.items()
    }


def _describe_fields(
    cls: type, references: dict[str, str], required: Collection[str] = ()
) -> dict[str, dict[str, object]]:
    hints = get_type_hints(cls)
    documented = _documented_attributes(cls)
    described: dict[str, dict[str, object]] = {}
    for f in fields(cls):
        info = {"description": documented.get(f.name, ""), **_describe_type(hints[f.name])}
        if f.name in references:
            info["refers_to"] = references[f.name]
        if "managed_by" in f.metadata:
            info["managed_by"] = f.metadata["managed_by"]
        elif f.name == "id":
            info["default"] = "made from what it says. A short, telling one is better"
        elif "defaults_to" in f.metadata:
            info["default"] = f.metadata["defaults_to"]
        elif f.name in required or has_no_default(f):
            info["required"] = True
        elif f.default not in (MISSING, None):
            info["default"] = serialize_value(f.default)
        described[f.name] = info
    return described


def _documented_attributes(cls: type) -> dict[str, str]:
    """Read what each field means from the ``Attributes`` part of the docstring."""
    _, _, section = (getdoc(cls) or "").partition("\nAttributes:\n")
    documented: dict[str, str] = {}
    name = ""
    for line in section.splitlines():
        entry = _ATTRIBUTE.fullmatch(line)
        if entry:
            name, documented[name] = entry.groups()
        elif name and line.strip():
            documented[name] += " " + line.strip()
    return documented


def _describe_type(annotation: object) -> dict[str, object]:
    if annotation is Any:
        return {"type": "any JSON value"}
    annotation = getattr(annotation, "__supertype__", annotation)
    origin = get_origin(annotation)
    if origin in (Union, UnionType):
        inner = next(arg for arg in get_args(annotation) if arg is not type(None))
        return _describe_type(inner)
    if origin in (set, list):
        return {"type": "list of text"}
    if origin is dict:
        return {"type": "mapping"}
    if annotation is date:
        return {"type": "date (YYYY-MM-DD)"}
    if issubclass(annotation, Enum):
        return {"type": "text", "choices": [member.value for member in annotation]}
    if is_dataclass(annotation):
        return {"type": "object", "fields": _describe_fields(annotation, {})}
    names = {str: "text", int: "whole number", float: "number", bool: "true or false"}
    return {"type": names[annotation]}


__all__ = ["describe_queries", "describe_resource", "describe_resources"]
