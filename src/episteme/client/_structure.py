"""Client helper implementations for structural support resources."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from ._types import ClientResult, listed
from ..epistemic.model import IndependenceGroup, PairwiseSeparation, Parameter
from ..epistemic.types import MeasurementRegime


class _EpistemeClientStructureHelpers:
    """Typed helpers for parameters and evidence-structure resources."""

    # ── Parameter ────────────────────────────────────────────────────

    def register_parameter(
        self,
        id: str | None,
        name: str,
        value: object,
        *,
        unit: str | None = None,
        uncertainty: object | None = None,
        source: str | None = None,
        last_modified: date | str | None = None,
        notes: str | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Parameter]:
        """Register a constant that analyses depend on."""
        return self.register(
            "parameter",
            dry_run=dry_run,
            id=id,
            name=name,
            value=value,
            unit=unit,
            uncertainty=uncertainty,
            source=source,
            last_modified=last_modified,
            notes=notes,
        )

    def get_parameter(self, identifier: str) -> ClientResult[Parameter]:
        return self.get("parameter", identifier)

    def list_parameters(self, **filters: object) -> ClientResult[list[Parameter]]:
        return self.list("parameter", **filters)

    def set_parameter(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Parameter]:
        return self.set("parameter", identifier, dry_run=dry_run, **payload)

    def remove_parameter(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Parameter]:
        return self.remove("parameter", identifier, dry_run=dry_run)

    # ── IndependenceGroup ────────────────────────────────────────────

    def register_independence_group(
        self,
        id: str | None,
        label: str,
        *,
        hypothesis_lineage: Iterable[str] | None = None,
        assumption_lineage: Iterable[str] | None = None,
        measurement_regime: MeasurementRegime | str | None = None,
        notes: str | None = None,
        dry_run: bool = False,
    ) -> ClientResult[IndependenceGroup]:
        """Register a group of predictions that share a derivation chain."""
        return self.register(
            "independence_group",
            dry_run=dry_run,
            id=id,
            label=label,
            hypothesis_lineage=listed(hypothesis_lineage),
            assumption_lineage=listed(assumption_lineage),
            measurement_regime=measurement_regime,
            notes=notes,
        )

    def get_independence_group(self, identifier: str) -> ClientResult[IndependenceGroup]:
        return self.get("independence_group", identifier)

    def list_independence_groups(self, **filters: object) -> ClientResult[list[IndependenceGroup]]:
        return self.list("independence_group", **filters)

    def set_independence_group(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[IndependenceGroup]:
        return self.set("independence_group", identifier, dry_run=dry_run, **payload)

    def remove_independence_group(self, identifier: str, *, dry_run: bool = False) -> ClientResult[IndependenceGroup]:
        return self.remove("independence_group", identifier, dry_run=dry_run)

    # ── PairwiseSeparation ───────────────────────────────────────────

    def register_pairwise_separation(
        self,
        id: str | None,
        group_a: str,
        group_b: str,
        basis: str,
        *,
        others: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[PairwiseSeparation]:
        """Register why two or more independence groups are separate evidence."""
        return self.register(
            "pairwise_separation",
            dry_run=dry_run,
            id=id,
            group_a=group_a,
            group_b=group_b,
            basis=basis,
            others=listed(others),
        )

    def get_pairwise_separation(self, identifier: str) -> ClientResult[PairwiseSeparation]:
        return self.get("pairwise_separation", identifier)

    def list_pairwise_separations(self, **filters: object) -> ClientResult[list[PairwiseSeparation]]:
        return self.list("pairwise_separation", **filters)

    def set_pairwise_separation(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[PairwiseSeparation]:
        return self.set("pairwise_separation", identifier, dry_run=dry_run, **payload)

    def remove_pairwise_separation(self, identifier: str, *, dry_run: bool = False) -> ClientResult[PairwiseSeparation]:
        return self.remove("pairwise_separation", identifier, dry_run=dry_run)


__all__ = ["_EpistemeClientStructureHelpers"]
