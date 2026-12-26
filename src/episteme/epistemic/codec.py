"""Shared conversion helpers for domain entities.

This module owns the translation between:
  - typed domain dataclasses
  - primitive payload dictionaries used by the gateway
  - primitive transport values exchanged at system boundaries

It also owns the canonical text form of a value, which is what content
hashes are computed over.

It contains no I/O and no business rules.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import MISSING, Field, fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from functools import lru_cache
import hashlib
import json
import types
from typing import Any, Union, get_args, get_origin, get_type_hints

from .model import (
    Acceptance,
    Analysis,
    Assumption,
    Experiment,
    Hypothesis,
    DeadEnd,
    Discovery,
    IndependenceGroup,
    Observation,
    PairwiseSeparation,
    Parameter,
    Prediction,
    Objective,
    Review,
)


ENTITY_TYPES: dict[str, type[object]] = {
    "hypothesis": Hypothesis,
    "assumption": Assumption,
    "prediction": Prediction,
    "analysis": Analysis,
    "objective": Objective,
    "discovery": Discovery,
    "dead_end": DeadEnd,
    "parameter": Parameter,
    "independence_group": IndependenceGroup,
    "pairwise_separation": PairwiseSeparation,
    "observation": Observation,
    "experiment": Experiment,
    "acceptance": Acceptance,
    "review": Review,
}
"""Mapping of canonical resource keys to their dataclass types.

Used by codec functions and the payload validator to resolve resource
names to model classes.
"""


_RESOURCES = {cls: resource for resource, cls in ENTITY_TYPES.items()}


COLLECTIONS: dict[str, str] = {
    "parameter": "parameters",
    "assumption": "assumptions",
    "analysis": "analyses",
    "objective": "objectives",
    "hypothesis": "hypotheses",
    "prediction": "predictions",
    "dead_end": "dead_ends",
    "independence_group": "independence_groups",
    "pairwise_separation": "pairwise_separations",
    "discovery": "discoveries",
    "experiment": "experiments",
    "observation": "observations",
    "acceptance": "acceptances",
    "review": "reviews",
}
"""Mapping of canonical resource keys to the graph attribute that holds them.

The order is the one entities are stored in.
"""


def get_entity_class(resource: str) -> type[object]:
    """Return the model dataclass for a canonical resource name.

    Args:
        resource: A canonical resource key such as ``"hypothesis"``,
            ``"prediction"``, or ``"independence_group"``.

    Returns:
        type[object]: The corresponding dataclass type (e.g.
            ``Hypothesis``, ``Prediction``).

    Raises:
        KeyError: If ``resource`` is not a recognized resource key.
    """
    try:
        return ENTITY_TYPES[resource]
    except KeyError as exc:
        raise KeyError(f"Unsupported resource type: {resource!r}") from exc


def resource_of(entity: object) -> str:
    """Return the canonical resource name of an entity.

    Args:
        entity: An instance of one of ``ENTITY_TYPES``.

    Raises:
        TypeError: If it is anything else.
    """
    try:
        return _RESOURCES[type(entity)]
    except KeyError:
        raise TypeError(f"{type(entity).__name__} is not a kind of record") from None


@lru_cache(maxsize=None)
def _type_hints(cls: type) -> dict[str, object]:
    """Resolve a dataclass's annotations once. Resolution is slow."""
    return get_type_hints(cls)


def entity_id_type(resource: str) -> object:
    """Return the NewType constructor for a resource's identifier field.

    Inspects the ``id`` field's type annotation on the model dataclass
    for the given resource and returns the NewType callable.

    Args:
        resource: A canonical resource key (e.g. ``"hypothesis"``).

    Returns:
        object: The NewType constructor (e.g. ``HypothesisId``) that can
            be called with a string to produce a typed identifier.

    Raises:
        KeyError: If ``resource`` is not a recognized resource key.
    """
    entity_cls = get_entity_class(resource)
    return _type_hints(entity_cls)["id"]


def status_enum_type(resource: str) -> type[Enum] | None:
    """Return the status Enum class for a resource, if one is defined.

    Checks whether the model dataclass for the given resource has a
    ``status`` field annotated with an ``Enum`` subclass.

    Args:
        resource: A canonical resource key (e.g. ``"prediction"``).

    Returns:
        type[Enum] | None: The status enum class (e.g.
            ``PredictionStatus``), or ``None`` if the resource does
            not have a status field.

    Raises:
        KeyError: If ``resource`` is not a recognized resource key.
    """
    entity_cls = get_entity_class(resource)
    annotation = _type_hints(entity_cls).get("status")
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return annotation
    return None


@lru_cache(maxsize=None)
def reference_fields(resource: str) -> dict[str, str]:
    """Return which fields of a resource hold entity IDs, and of what kind.

    Args:
        resource: A canonical resource key (e.g. ``"prediction"``).

    Returns:
        dict[str, str]: Maps field name to the referenced resource key, for
            example ``{"hypothesis_ids": "hypothesis"}``. Covers single IDs,
            sets of IDs, and mappings keyed by ID. The entity's own ``id``
            is not included.
    """
    resource_by_id_type = {entity_id_type(key): key for key in ENTITY_TYPES}
    found: dict[str, str] = {}
    for name, annotation in _type_hints(get_entity_class(resource)).items():
        if name == "id":
            continue
        candidates = (annotation, *get_args(annotation)[:1])
        for candidate in candidates:
            if getattr(candidate, "__supertype__", None) and candidate in resource_by_id_type:
                found[name] = resource_by_id_type[candidate]
    return found


@lru_cache(maxsize=None)
def managed_fields(resource: str) -> dict[str, str]:
    """Return the fields callers may not write, and who maintains each one.

    Args:
        resource: A canonical resource key (e.g. ``"assumption"``).

    Returns:
        dict[str, str]: Maps field name to a phrase naming its owner.
    """
    return {
        f.name: f.metadata["managed_by"]
        for f in fields(get_entity_class(resource))
        if "managed_by" in f.metadata
    }


def wrap_lone_items(cls: type, payload: Mapping[str, object]) -> dict[str, object]:
    """Put a lone string given for a list into a list of its own.

    ``{"hypothesis_ids": "H-1"}`` means ``{"hypothesis_ids": ["H-1"]}``. The
    fields of a nested record, such as a rationale's ``evidence_refs``, are
    treated alike.

    Args:
        cls: The entity or record class the payload is for.
        payload: Its fields, as given.

    Returns:
        dict[str, object]: The payload, with each such string in a list.
    """
    hints = get_type_hints(cls)
    wrapped = dict(payload)
    for name, value in payload.items():
        annotation = hints.get(name)
        if get_origin(annotation) in (Union, types.UnionType):
            [annotation, *_] = [a for a in get_args(annotation) if a is not type(None)]
        if isinstance(value, str) and get_origin(annotation) in (list, set, frozenset):
            wrapped[name] = [value]
        elif isinstance(value, Mapping) and is_dataclass(annotation):
            wrapped[name] = wrap_lone_items(annotation, value)
    return wrapped


def normalize_payload(payload: Mapping[str, object]) -> dict[str, object]:
    """Convert mixed Python values to primitive transport values.

    Recursively serializes all values in the payload: enums become
    their ``.value``, dates become ISO strings, sets become sorted
    lists, and dataclass instances become dicts.

    Args:
        payload: A mapping of field names to Python values, possibly
            containing enums, dates, sets, or nested dataclasses.

    Returns:
        dict[str, object]: A new dictionary with all keys converted
            to strings and all values serialized to transport-friendly
            primitives.
    """
    return {str(key): serialize_value(value) for key, value in payload.items()}


def has_no_default(field: Field) -> bool:
    """Whether a dataclass field has to be given when making one."""
    return field.default is MISSING and field.default_factory is MISSING


def build_entity(resource: str, payload: Mapping[str, object]) -> object:
    """Construct a typed domain entity from a primitive payload mapping.

    Normalizes the payload, then coerces each field value to the type
    declared by the entity's dataclass annotations (e.g. strings to
    enums, lists to sets, ISO date strings to ``date`` objects).

    Args:
        resource: A canonical resource key (e.g. ``"hypothesis"``).
        payload: A mapping of field names to primitive values. A field that
            is absent, or ``None``, takes its default from the dataclass.

    Returns:
        object: A fully constructed dataclass instance of the
            appropriate entity type.

    Raises:
        KeyError: If ``resource`` is not a recognized resource key.
        TypeError: If a field is unknown, a required field is missing, or a
            value cannot be coerced to its annotated type.
        ValueError: If an enum value string does not match any member.
    """
    return _build_dataclass(get_entity_class(resource), normalize_payload(payload))


def _build_dataclass(cls: type, values: Mapping[str, object]) -> object:
    """Construct a dataclass from primitive values, coercing each field.

    An unknown key is an error rather than being dropped: silently losing a
    misspelled field would lose research data.
    """
    type_hints = _type_hints(cls)
    known = {f.name: f for f in fields(cls)}
    unknown = sorted(set(values) - set(known))
    if unknown:
        raise TypeError(f"{cls.__name__} has no field(s) {unknown}")

    kwargs: dict[str, object] = {}
    for name, f in known.items():
        value = values.get(name)
        if value is None:
            if has_no_default(f):
                if not f.metadata.get("may_be_empty"):
                    raise TypeError(f"{name}: a value is required")
                kwargs[name] = None
            continue
        try:
            kwargs[name] = _coerce_value(value, type_hints[name])
        except (TypeError, ValueError) as exc:
            kind = TypeError if isinstance(exc, TypeError) else ValueError
            raise kind(f"{name}: {exc}") from exc
    return cls(**kwargs)


def deserialize_entity(resource: str, payload: Mapping[str, object]) -> object:
    """Construct a typed domain entity from a primitive payload.

    This is an alias for ``build_entity`` used when decoding gateway
    responses back into typed domain objects on the client side.

    Args:
        resource: A canonical resource key (e.g. ``"hypothesis"``).
        payload: A mapping of field names to primitive values.

    Returns:
        object: A fully constructed dataclass instance.
    """
    return build_entity(resource, payload)


NEWER = "If a newer version of Episteme wrote it, update yours"
"""What to do about a record that cannot be read, though nobody has damaged it."""


def read_entity(resource: str, stored: Mapping[str, object]) -> object:
    """Construct an entity from what storage holds of it.

    Raises:
        ValueError: If this version of Episteme cannot read it. Names the entity.
    """
    try:
        return build_entity(resource, stored)
    except (TypeError, ValueError, AttributeError) as exc:
        name = stored.get("id") if isinstance(stored, Mapping) else stored
        raise ValueError(f"cannot read {resource} {name!r}: {exc}. {NEWER}") from exc


_PLAIN = frozenset({str, int, float, bool, type(None)})
"""Types that need no conversion. Not their subclasses: ``np.float64`` is a ``float``."""


def serialize_value(value: object) -> object:
    """Recursively serialize a Python value to primitive transport values.

    Handles dataclass instances, enums, dates, sets, lists, tuples,
    and dicts. Sets are converted to sorted lists for deterministic
    output. Dict keys are sorted alphabetically. Array-library scalars and
    arrays (NumPy and lookalikes) become plain numbers and nested lists.

    Args:
        value: Any Python value to serialize.

    Returns:
        object: A transport-friendly primitive (str, int, float, bool,
            None, list, or dict).
    """
    if type(value) in _PLAIN:
        return value

    if is_dataclass(value) and not isinstance(value, type):
        return entity_to_dict(value)

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, date):
        return value.isoformat()

    if isinstance(value, (set, frozenset)):
        serialized = [serialize_value(item) for item in value]
        return sorted(serialized, key=_sort_key)

    if isinstance(value, (list, tuple)):
        return [serialize_value(item) for item in value]

    if isinstance(value, Mapping):
        items = sorted(value.items(), key=lambda item: str(item[0]))
        return {
            str(serialize_value(key)): serialize_value(item_value)
            for key, item_value in items
        }

    # Duck-typed so the kernel keeps zero dependencies.
    to_builtin = getattr(value, "tolist", None)
    if callable(to_builtin):
        return serialize_value(to_builtin())

    return value


def is_transportable(value: object) -> bool:
    """Whether a serialized value survives a JSON round trip unchanged.

    Args:
        value: The output of ``serialize_value``.

    Returns:
        bool: ``False`` if any part of the value has no JSON form, such as
            a ``complex`` number or ``bytes``.
    """
    if isinstance(value, dict):
        return all(isinstance(k, str) and is_transportable(v) for k, v in value.items())
    if isinstance(value, list):
        return all(is_transportable(item) for item in value)
    return value is None or isinstance(value, (str, int, float, bool))


def content_hash(value: object) -> str:
    """Return the SHA-256 hex digest of a value's canonical text form.

    Equal content always hashes equally, whatever order sets or mappings
    were built in and whether or not the value has been through a save.

    Args:
        value: Any value ``serialize_value`` accepts.

    Returns:
        str: 64 hexadecimal characters.
    """
    text = json.dumps(
        serialize_value(value), sort_keys=True, separators=(",", ":"), default=repr
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def entity_to_dict(entity: object) -> dict[str, object]:
    """Serialize a domain dataclass instance to a primitive payload mapping.

    Each field on the dataclass is serialized via ``serialize_value``.
    The result is a flat mapping suitable for boundary transport.

    Args:
        entity: A dataclass instance to serialize. Must be an instance,
            not a class.

    Returns:
        dict[str, object]: A mapping of ``{field_name: serialized_value}``
            for every field on the dataclass, except those that are only
            stored if they are given (see ``model.IF_GIVEN``).

    Raises:
        TypeError: If ``entity`` is not a dataclass instance.
    """
    if not is_dataclass(entity) or isinstance(entity, type):
        raise TypeError(f"Expected dataclass instance, got {type(entity)!r}")

    return {
        field.name: serialize_value(value) for field in fields(entity)
        if (value := getattr(entity, field.name)) is not None or "if_given" not in field.metadata
    }


def written(resource: str, item: Mapping[str, object]) -> dict[str, str]:
    """Return the text that someone wrote in an entity, by field name.

    References to other entities, statuses and what the graph keeps up itself
    are left out.

    Args:
        resource: The entity's resource key.
        item: The entity, as ``entity_to_dict`` gives it.
    """
    skipped = _unwritten(resource)
    found = {}
    for name, value in item.items():
        if name in skipped:
            continue
        if isinstance(value, dict):
            value = value.get("text")    # an adjudication rationale
        if isinstance(value, list):
            value = "\n".join(entry for entry in value if isinstance(entry, str))
        if isinstance(value, str):
            found[name] = value
    return found


@lru_cache(maxsize=None)
def _unwritten(resource: str) -> frozenset[str]:
    return frozenset({*managed_fields(resource), *reference_fields(resource), "status"})


def _coerce_value(value: object, annotation: object) -> object:
    """Coerce a primitive value to the type declared by a dataclass annotation.

    Handles NewType wrappers, Optional/Union types, sets, lists, dicts,
    dates, enums, and primitive types. Recursively coerces container
    contents.

    Args:
        value: The raw value from a deserialized payload.
        annotation: The type annotation from the dataclass field.

    Returns:
        object: The value coerced to the target type.

    Raises:
        TypeError: If the value's structure is incompatible with the
            annotation (e.g. a string where an iterable is expected).
        ValueError: If coercion fails (e.g. an invalid enum member
            string).
    """
    if value is None or annotation in (Any, object):
        return value
    if hasattr(annotation, "__supertype__"):
        return annotation(_coerce_value(value, annotation.__supertype__))
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        return _coerce_to_any(value, get_args(annotation))
    if origin in (set, frozenset, list):
        if not isinstance(value, (list, tuple, set, frozenset)):
            raise TypeError(f"expected a list, got {value!r}")
        items = (_coerce_value(item, get_args(annotation)[0]) for item in value)
        return list(items) if origin is list else set(items)
    if origin is dict:
        key_type, value_type = get_args(annotation)
        return {
            _coerce_value(key, key_type): _coerce_value(item, value_type)
            for key, item in _mapping(value).items()
        }
    if isinstance(annotation, type):
        return _coerce_to_class(value, annotation)
    return value


def _coerce_to_any(value: object, annotations: Iterable[object]) -> object:
    """Coerce a value to the first of several types that takes it."""
    failure: Exception | None = None
    for annotation in annotations:
        if annotation is not type(None):
            try:
                return _coerce_value(value, annotation)
            except (TypeError, ValueError) as exc:
                failure = exc
    raise failure or ValueError(f"Cannot coerce {value!r}")


def _coerce_to_class(value: object, cls: type) -> object:
    """Coerce a value to a date, an enum member, a dataclass, or a primitive type."""
    if cls is date:
        if not isinstance(value, str):
            raise TypeError(f"expected an ISO date (YYYY-MM-DD), got {value!r}")
        # Accepts a full timestamp too, keeping only the day.
        return datetime.fromisoformat(value).date()
    if issubclass(cls, Enum):
        try:
            return cls(value)
        except ValueError:
            allowed = ", ".join(repr(member.value) for member in cls)
            raise ValueError(
                f"{value!r} is not a valid {cls.__name__} (use one of {allowed})"
            ) from None
    if is_dataclass(cls):
        if isinstance(value, str):
            # Shorthand for the first field. Also how a plain-string
            # adjudication_rationale from an older graph file is read.
            value = {fields(cls)[0].name: value}
        return _build_dataclass(cls, _mapping(value))
    if cls not in (str, int, float, bool) or isinstance(value, cls):
        return value
    if cls is str and isinstance(value, (list, dict)):
        raise TypeError(f"expected text, got {value!r}")
    if cls is int and isinstance(value, float) and not value.is_integer():
        raise ValueError(f"expected a whole number, got {value!r}")
    return cls(value)


def _mapping(value: object) -> Mapping:
    """Return a value that has to be a mapping."""
    if not isinstance(value, Mapping):
        raise TypeError(f"expected a mapping, got {value!r}")
    return value


def _sort_key(value: object) -> str:
    """Return a string sort key for arbitrary serialized values.

    Used to produce deterministic ordering of set elements and
    dictionary keys during serialization.

    Args:
        value: Any serialized value.

    Returns:
        str: The ``repr()`` of the value, suitable for lexicographic
            sorting.
    """
    return repr(value)
