"""Built-in gateway metadata catalogs.

These tables centralize the built-in resource and query metadata used by
the gateway without mixing them into gateway orchestration code.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ResourceSpec:
    """What the gateway needs to know about a kind of record.

    What the model itself says is not repeated here: its fields, the links it
    has, and the statuses it can go through.

    Attributes:
        id_prefix: What IDs begin with, for entities registered without one.
        invalidating_statuses: Statuses that record that something turned out
            to be wrong. Moving an entity into one is never blocked by the
            CRITICAL findings it causes downstream: those findings are the
            point of recording it.
        author_path: Where the identity of whoever wrote the entity is kept,
            as a path of field names. Filled in from the gateway's
            ``agent_id``. Empty when the resource records no author.
        change_stamps: Maps a field to the date field that records when it
            last changed.
        brief: The fields that say what an entity is about, the most telling
            one first. For lists and search results.
        rare: Fields that few entities need. ``describe`` only names them,
            unless asked for all.
    """

    id_prefix: str
    invalidating_statuses: frozenset[str] = frozenset()
    author_path: tuple[str, ...] = ()
    change_stamps: Mapping[str, str] = field(default_factory=dict)
    brief: tuple[str, ...] = ()
    rare: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuerySpec:
    """Metadata describing a named read-only query exposed by the gateway.

    Each entry in ``QUERY_SPECS`` maps a caller-facing query name to the
    concrete ``GraphReader`` method that implements it.

    Attributes:
        method_name: Name of the ``GraphReader`` method to call,
            e.g. ``"hypothesis_lineage"``.
        takes: The resource whose ID it takes, e.g. ``"hypothesis"``.
        answers: What it returns, in one sentence.
    """

    method_name: str
    takes: str
    answers: str


RESOURCE_SPECS: dict[str, ResourceSpec] = {
    "hypothesis": ResourceSpec(
        "H",
        invalidating_statuses=frozenset({"retracted"}),
        brief=("statement", "status"), rare=("parameter_constraints", "tags"),
    ),
    "assumption": ResourceSpec(
        "A",
        invalidating_statuses=frozenset({"falsified"}),
        brief=("statement", "status"),
    ),
    "prediction": ResourceSpec(
        "P",
        author_path=("adjudication_rationale", "authored_by"),
        brief=("observable", "predicted", "status"),
        rare=(
            "measurement_regime", "observed_bound", "specification", "independence_group",
            "correlation_tags", "stress_criteria", "benchmark_source", "source", "tags",
        ),
    ),
    "analysis": ResourceSpec(
        "AN",
        brief=("path", "last_result_date"),
    ),
    "objective": ResourceSpec(
        "OBJ",
        brief=("title", "kind", "status"),
        rare=("related_dead_ends", "related_observations", "source", "tags"),
    ),
    "discovery": ResourceSpec(
        "D",
        brief=("title", "status"),
    ),
    "dead_end": ResourceSpec(
        "DE",
        brief=("title", "status"),
    ),
    "parameter": ResourceSpec(
        "PAR",
        change_stamps={"value": "last_modified"},
        brief=("name", "value", "unit"),
    ),
    "independence_group": ResourceSpec(
        "IG",
        brief=("label",),
    ),
    "pairwise_separation": ResourceSpec(
        "PS",
        brief=("basis", "group_a", "group_b"),
    ),
    "observation": ResourceSpec(
        "OBS",
        author_path=("recorded_by",),
        brief=("description", "value", "date", "status"),
        rare=("systematic_uncertainty", "experiment", "related_assumptions", "tags"),
    ),
    "experiment": ResourceSpec(
        "EXP",
        brief=("title", "status"),
    ),
    "acceptance": ResourceSpec(
        "AC",
        author_path=("accepted_by",),
        brief=("finding", "source", "reason"),
    ),
    "review": ResourceSpec(
        "R",
        brief=(
            "note", "found", "agrees", "by", "prediction", "hypothesis", "assumption", "discovery",
            "reply",
        ),
    ),
}
"""Mapping of canonical resource keys to their ``ResourceSpec`` descriptors.

Covers all built-in entity types. The gateway resolves operations
(register, get, list, set, transition, remove) against this table.
"""


QUERY_SPECS: dict[str, QuerySpec] = {
    spec.method_name: spec for spec in (
        QuerySpec("hypothesis_lineage", "hypothesis", "Every hypothesis it is derived from."),
        QuerySpec("assumption_lineage", "hypothesis", "Every assumption it rests on."),
        QuerySpec(
            "prediction_implicit_assumptions", "prediction",
            "Every assumption it rests on, also by way of its hypotheses.",
        ),
        QuerySpec(
            "refutation_impact", "prediction",
            "What its refutation calls into question, and what else would fall along with that.",
        ),
        QuerySpec(
            "assumption_support_status", "assumption", "What rests on it, and what tests it.",
        ),
        QuerySpec(
            "predictions_depending_on_hypothesis", "hypothesis",
            "Every prediction that follows from it, or from what is built on it.",
        ),
        QuerySpec(
            "hypotheses_depending_on_hypothesis", "hypothesis", "Every hypothesis built on it.",
        ),
        QuerySpec("hypotheses_using_assumption", "assumption", "The hypotheses that name it."),
        QuerySpec(
            "parameter_impact", "parameter",
            "The analyses, hypotheses and predictions that a change of its value affects.",
        ),
    )
}
"""Mapping of query names to their ``QuerySpec`` descriptors.

Each entry declares a named read-only query that the gateway exposes via
``Gateway.query(query_type, **params)``. A query takes the ID of one record, as
the parameter named after its resource.
"""


def spec_of(resource: str) -> ResourceSpec:
    """Return the ``ResourceSpec`` for a resource key.

    Raises:
        KeyError: If there is no such resource, naming those there are.
    """
    if resource not in RESOURCE_SPECS:
        raise KeyError(f"Unknown resource: {resource!r} (use one of {', '.join(RESOURCE_SPECS)})")
    return RESOURCE_SPECS[resource]


__all__ = ["QUERY_SPECS", "QuerySpec", "RESOURCE_SPECS", "ResourceSpec", "spec_of"]
