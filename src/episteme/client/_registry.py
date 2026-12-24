"""Client helper implementations for narrative and registry resources."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from ._types import ClientResult, listed
from ..epistemic.model import Acceptance, DeadEnd, Discovery, Objective, Review
from ..epistemic.types import (
    DeadEndStatus,
    DiscoveryStatus,
    ObjectiveKind,
    ObjectiveStatus,
)


class _EpistemeClientRegistryHelpers:
    """Typed helpers for objectives, discoveries, dead ends, acceptances, and reviews."""

    # ── Objective ────────────────────────────────────────────────────

    def register_objective(
        self,
        id: str | None,
        title: str,
        kind: ObjectiveKind | str,
        status: ObjectiveStatus | str = ObjectiveStatus.ACTIVE,
        *,
        summary: str | None = None,
        success_criteria: str | None = None,
        related_predictions: Iterable[str] | None = None,
        related_dead_ends: Iterable[str] | None = None,
        related_discoveries: Iterable[str] | None = None,
        related_observations: Iterable[str] | None = None,
        superseded_by: str | None = None,
        source: str | None = None,
        notes: str | None = None,
        created: date | str | None = None,
        tags: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Objective]:
        """Register a research objective."""
        return self.register(
            "objective",
            dry_run=dry_run,
            id=id,
            title=title,
            kind=kind,
            status=status,
            summary=summary,
            success_criteria=success_criteria,
            related_predictions=listed(related_predictions),
            related_dead_ends=listed(related_dead_ends),
            related_discoveries=listed(related_discoveries),
            related_observations=listed(related_observations),
            superseded_by=superseded_by,
            source=source,
            notes=notes,
            created=created,
            tags=listed(tags),
        )

    def get_objective(self, identifier: str) -> ClientResult[Objective]:
        return self.get("objective", identifier)

    def list_objectives(self, **filters: object) -> ClientResult[list[Objective]]:
        return self.list("objective", **filters)

    def set_objective(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Objective]:
        return self.set("objective", identifier, dry_run=dry_run, **payload)

    def transition_objective(
        self,
        identifier: str,
        new_status: ObjectiveStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Objective]:
        return self.transition("objective", identifier, new_status, dry_run=dry_run)

    def remove_objective(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Objective]:
        return self.remove("objective", identifier, dry_run=dry_run)

    # ── Discovery ────────────────────────────────────────────────────

    def register_discovery(
        self,
        id: str | None,
        title: str,
        date: date | str | None,
        summary: str,
        impact: str,
        status: DiscoveryStatus | str = DiscoveryStatus.NEW,
        *,
        related_hypotheses: Iterable[str] | None = None,
        related_predictions: Iterable[str] | None = None,
        references: Iterable[str] | None = None,
        source: str | None = None,
        notes: str | None = None,
        tags: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Discovery]:
        """Register a significant finding. A ``date`` of ``None`` means today."""
        return self.register(
            "discovery",
            dry_run=dry_run,
            id=id,
            title=title,
            date=date,
            summary=summary,
            impact=impact,
            status=status,
            related_hypotheses=listed(related_hypotheses),
            related_predictions=listed(related_predictions),
            references=listed(references),
            source=source,
            notes=notes,
            tags=listed(tags),
        )

    def get_discovery(self, identifier: str) -> ClientResult[Discovery]:
        return self.get("discovery", identifier)

    def list_discoveries(self, **filters: object) -> ClientResult[list[Discovery]]:
        return self.list("discovery", **filters)

    def set_discovery(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Discovery]:
        return self.set("discovery", identifier, dry_run=dry_run, **payload)

    def transition_discovery(
        self,
        identifier: str,
        new_status: DiscoveryStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Discovery]:
        return self.transition("discovery", identifier, new_status, dry_run=dry_run)

    def remove_discovery(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Discovery]:
        return self.remove("discovery", identifier, dry_run=dry_run)

    # ── DeadEnd ──────────────────────────────────────────────────────

    def register_dead_end(
        self,
        id: str | None,
        title: str,
        description: str,
        status: DeadEndStatus | str = DeadEndStatus.ACTIVE,
        *,
        related_hypotheses: Iterable[str] | None = None,
        related_predictions: Iterable[str] | None = None,
        references: Iterable[str] | None = None,
        source: str | None = None,
        notes: str | None = None,
        created: date | str | None = None,
        tags: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[DeadEnd]:
        """Register an approach that did not work, and why."""
        return self.register(
            "dead_end",
            dry_run=dry_run,
            id=id,
            title=title,
            description=description,
            status=status,
            related_hypotheses=listed(related_hypotheses),
            related_predictions=listed(related_predictions),
            references=listed(references),
            source=source,
            notes=notes,
            created=created,
            tags=listed(tags),
        )

    def get_dead_end(self, identifier: str) -> ClientResult[DeadEnd]:
        return self.get("dead_end", identifier)

    def list_dead_ends(self, **filters: object) -> ClientResult[list[DeadEnd]]:
        return self.list("dead_end", **filters)

    def set_dead_end(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[DeadEnd]:
        return self.set("dead_end", identifier, dry_run=dry_run, **payload)

    def transition_dead_end(
        self,
        identifier: str,
        new_status: DeadEndStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[DeadEnd]:
        return self.transition("dead_end", identifier, new_status, dry_run=dry_run)

    def remove_dead_end(self, identifier: str, *, dry_run: bool = False) -> ClientResult[DeadEnd]:
        return self.remove("dead_end", identifier, dry_run=dry_run)

    # ── Acceptance ───────────────────────────────────────────────────

    def register_acceptance(
        self,
        id: str | None,
        source: str,
        finding: str,
        reason: str,
        *,
        accepted_by: str | None = None,
        created: date | str | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Acceptance]:
        """Accept a finding by its source and wording. ``accept`` does this for you."""
        return self.register(
            "acceptance",
            dry_run=dry_run,
            id=id,
            source=source,
            finding=finding,
            reason=reason,
            accepted_by=accepted_by,
            created=created,
        )

    def get_acceptance(self, identifier: str) -> ClientResult[Acceptance]:
        return self.get("acceptance", identifier)

    def list_acceptances(self, **filters: object) -> ClientResult[list[Acceptance]]:
        return self.list("acceptance", **filters)

    def set_acceptance(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Acceptance]:
        return self.set("acceptance", identifier, dry_run=dry_run, **payload)

    def remove_acceptance(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Acceptance]:
        """Withdraw an acceptance, so that the finding is open again."""
        return self.remove("acceptance", identifier, dry_run=dry_run)

    # ── Review ───────────────────────────────────────────────────────

    def get_review(self, identifier: str) -> ClientResult[Review]:
        return self.get("review", identifier)

    def list_reviews(self, **filters: object) -> ClientResult[list[Review]]:
        return self.list("review", **filters)

    def set_review(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Review]:
        """Change the ``note`` or the ``reply``. Give another ``review`` to change what it says."""
        return self.set("review", identifier, dry_run=dry_run, **payload)

    def transition_review(
        self, identifier: str, new_status: object, *, dry_run: bool = False
    ) -> ClientResult[Review]:
        return self.transition("review", identifier, new_status, dry_run=dry_run)

    def remove_review(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Review]:
        """Remove a review given by mistake. Use ``withdraw_review`` for one that no longer holds."""
        return self.remove("review", identifier, dry_run=dry_run)

    def reply_to_review(
        self, identifier: str, reply: str, *, dry_run: bool = False
    ) -> ClientResult[Review]:
        """Answer a review. An objection stays open until whoever raised it withdraws it."""
        return self.set("review", identifier, dry_run=dry_run, reply=reply)

    def withdraw_review(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Review]:
        """Take back a review. That closes an objection."""
        return self.transition("review", identifier, "withdrawn", dry_run=dry_run)


__all__ = ["_EpistemeClientRegistryHelpers"]
