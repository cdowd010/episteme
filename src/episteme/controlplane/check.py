"""Read-only structural diagnostics.

Pure functions that inspect the epistemic graph and return findings without
mutating state or performing I/O. Managed-prose operations (which carry
a filesystem collaborator) live in ``prose.py``.
"""
from __future__ import annotations

from collections.abc import Mapping

from ..epistemic.codec import ENTITY_TYPES, reference_fields
from ..epistemic.invariants import validate_stale_analyses
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import Finding, Severity
from ._gateway_catalog import RESOURCE_SPECS

# (owning resource, forward field, linked resource, backlink field)
BACKLINKS = (
    ("hypothesis", "assumptions", "assumption", "used_in_hypotheses"),
    ("hypothesis", "analyses", "analysis", "hypotheses_covered"),
    ("hypothesis", "objectives", "objective", "motivates_hypotheses"),
    ("prediction", "tests_assumptions", "assumption", "tested_by"),
    ("prediction", "independence_group", "independence_group", "member_predictions"),
    ("analysis", "uses_parameters", "parameter", "used_in_analyses"),
    ("observation", "predictions", "prediction", "observations"),
    ("observation", "experiment", "experiment", "observations"),
)


# ── Diagnostics ──────────────────────────────────────────────────


def check_refs(graph: EpistemicGraphPort) -> list[Finding]:
    """Verify all cross-references in the epistemic graph are consistent.

    Checks that every ID reference points to an existing entity, and that
    every two-way link is recorded on both ends, and that nothing depends on
    itself. The graph's own mutations guarantee this, so findings here mean
    the data was changed some other way, by editing the stored file or merging
    two versions for example.

    Args:
        graph: The epistemic graph to check.

    Returns:
        list[Finding]: One CRITICAL finding per broken link.
    """
    findings: list[Finding] = []

    for resource in ENTITY_TYPES:
        collection = RESOURCE_SPECS[resource].collection_attr
        for field, target in reference_fields(resource).items():
            known = getattr(graph, RESOURCE_SPECS[target].collection_attr)
            for identifier, entity in getattr(graph, collection).items():
                for ref in sorted(_ids(getattr(entity, field)) - known.keys()):
                    findings.append(Finding(
                        Severity.CRITICAL,
                        f"{collection}/{identifier}",
                        f"{field} references {target} {ref!r}, which does not exist",
                    ))

    for owner, forward, target, backward in BACKLINKS:
        owner_attr = RESOURCE_SPECS[owner].collection_attr
        target_attr = RESOURCE_SPECS[target].collection_attr
        owners, targets = getattr(graph, owner_attr), getattr(graph, target_attr)
        forward_links = {
            (oid, tid) for oid, entity in owners.items()
            for tid in _ids(getattr(entity, forward)) if tid in targets
        }
        backward_links = {
            (oid, tid) for tid, entity in targets.items()
            for oid in _ids(getattr(entity, backward)) if oid in owners
        }
        for oid, tid in sorted(forward_links - backward_links):
            findings.append(Finding(
                Severity.CRITICAL,
                f"{target_attr}/{tid}",
                f"{backward} is missing {oid!r}, whose {forward} links here",
            ))
        for oid, tid in sorted(backward_links - forward_links):
            findings.append(Finding(
                Severity.CRITICAL,
                f"{target_attr}/{tid}",
                f"{backward} lists {oid!r}, whose {forward} does not link here",
            ))

    for resource in ("hypothesis", "assumption"):
        collection = RESOURCE_SPECS[resource].collection_attr
        for identifier in _in_a_circle(getattr(graph, collection)):
            findings.append(Finding(
                Severity.CRITICAL,
                f"{collection}/{identifier}",
                "depends_on leads back to itself: circular reasoning",
            ))

    return findings


def check_stale(graph: EpistemicGraphPort) -> list[Finding]:
    """Identify analyses that should be reviewed after parameter changes.

    Reports every analysis whose recorded result predates a change in a
    parameter it uses, naming the downstream predictions. These findings are
    also part of full validation.

    Additionally reports analyses that have never been run but depend on a
    parameter with a recorded modification date.

    Args:
        graph: The epistemic graph to check.

    Returns:
        list[Finding]: WARNING findings for stale analyses and their
            downstream predictions.
    """
    findings = validate_stale_analyses(graph)
    for anid, analysis in graph.analyses.items():
        if analysis.last_result is not None or analysis.last_result_date is not None:
            continue
        modified = sorted(
            pid for pid in analysis.uses_parameters
            if pid in graph.parameters and graph.parameters[pid].last_modified is not None
        )
        if modified:
            findings.append(Finding(
                Severity.WARNING,
                f"analyses/{anid}",
                f"Analysis {anid} has never been run but depends on "
                f"parameter(s) {modified} with recorded modifications",
            ))
    return findings


def _in_a_circle(entities: Mapping[str, object]) -> list[str]:
    """Return the entities that depend on themselves, directly or not."""
    # Take away what depends on nothing, over and over. Circles remain, with
    # whatever depends on them. The same from the other end leaves only circles.
    links = {i: {d for d in e.depends_on if d in entities} for i, e in entities.items()}
    while True:
        needed = set().union(*links.values())
        remaining = {
            i: {d for d in targets if d in links}
            for i, targets in links.items() if targets and i in needed
        }
        remaining = {i: targets & remaining.keys() for i, targets in remaining.items()}
        if remaining == links:
            return sorted(links)
        links = remaining


def _ids(value: object) -> set[str]:
    """Return the IDs held by a single-ID, set, or ID-keyed mapping field."""
    if value is None:
        return set()
    if isinstance(value, str):
        return {value}
    return set(value)


__all__ = ["BACKLINKS", "check_refs", "check_stale"]
