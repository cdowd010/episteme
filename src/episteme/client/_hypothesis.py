"""Client helper implementations for core hypothesis resources."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date

from ._types import ClientResult, listed
from ..epistemic.model import (
    AdjudicationRationale,
    Analysis,
    Assumption,
    Experiment,
    Hypothesis,
    Observation,
    Prediction,
)
from ..epistemic.types import (
    AssumptionStatus,
    AssumptionType,
    ConfidenceTier,
    Criticality,
    EvidenceKind,
    ExperimentStatus,
    HypothesisCategory,
    HypothesisStatus,
    HypothesisType,
    MeasurementRegime,
    ObservationStatus,
    PredictionStatus,
    SourceRead,
)


class _EpistemeClientHypothesisHelpers:
    """Typed helpers for the reasoning chain and the evidence that bears on it."""

    # ── Hypothesis ───────────────────────────────────────────────────

    def register_hypothesis(
        self,
        id: str | None,
        statement: str,
        *,
        type: HypothesisType | str = HypothesisType.DERIVED,
        scope: str = "global",
        refutation_criteria: str | None = None,
        status: HypothesisStatus | str | None = None,
        category: HypothesisCategory | str | None = None,
        assumptions: Iterable[str] | None = None,
        depends_on: Iterable[str] | None = None,
        analyses: Iterable[str] | None = None,
        objectives: Iterable[str] | None = None,
        observations: Iterable[str] | None = None,
        parameter_constraints: Mapping[str, str] | None = None,
        superseded_by: str | None = None,
        source: str | None = None,
        notes: str | None = None,
        created: date | str | None = None,
        tags: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Hypothesis]:
        """Register a falsifiable assertion."""
        return self.register(
            "hypothesis",
            dry_run=dry_run,
            id=id,
            statement=statement,
            type=type,
            scope=scope,
            refutation_criteria=refutation_criteria,
            status=status,
            category=category,
            assumptions=listed(assumptions),
            depends_on=listed(depends_on),
            analyses=listed(analyses),
            objectives=listed(objectives),
            observations=listed(observations),
            parameter_constraints=parameter_constraints,
            superseded_by=superseded_by,
            source=source,
            notes=notes,
            created=created,
            tags=listed(tags),
        )

    def get_hypothesis(self, identifier: str) -> ClientResult[Hypothesis]:
        return self.get("hypothesis", identifier)

    def list_hypotheses(self, **filters: object) -> ClientResult[list[Hypothesis]]:
        return self.list("hypothesis", **filters)

    def set_hypothesis(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Hypothesis]:
        return self.set("hypothesis", identifier, dry_run=dry_run, **payload)

    def transition_hypothesis(
        self,
        identifier: str,
        new_status: HypothesisStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Hypothesis]:
        return self.transition("hypothesis", identifier, new_status, dry_run=dry_run)

    def remove_hypothesis(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Hypothesis]:
        return self.remove("hypothesis", identifier, dry_run=dry_run)

    # ── Assumption ───────────────────────────────────────────────────

    def register_assumption(
        self,
        id: str | None,
        statement: str,
        type: AssumptionType | str = AssumptionType.EMPIRICAL,
        *,
        scope: str = "global",
        criticality: Criticality | str | None = None,
        status: AssumptionStatus | str | None = None,
        falsifiable_consequence: str | None = None,
        depends_on: Iterable[str] | None = None,
        source: str | None = None,
        notes: str | None = None,
        created: date | str | None = None,
        tags: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Assumption]:
        """Register a premise taken as given."""
        return self.register(
            "assumption",
            dry_run=dry_run,
            id=id,
            statement=statement,
            type=type,
            scope=scope,
            criticality=criticality,
            status=status,
            falsifiable_consequence=falsifiable_consequence,
            depends_on=listed(depends_on),
            source=source,
            notes=notes,
            created=created,
            tags=listed(tags),
        )

    def get_assumption(self, identifier: str) -> ClientResult[Assumption]:
        return self.get("assumption", identifier)

    def list_assumptions(self, **filters: object) -> ClientResult[list[Assumption]]:
        return self.list("assumption", **filters)

    def set_assumption(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Assumption]:
        return self.set("assumption", identifier, dry_run=dry_run, **payload)

    def transition_assumption(
        self,
        identifier: str,
        new_status: AssumptionStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Assumption]:
        return self.transition("assumption", identifier, new_status, dry_run=dry_run)

    def remove_assumption(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Assumption]:
        return self.remove("assumption", identifier, dry_run=dry_run)

    # ── Prediction ───────────────────────────────────────────────────

    def register_prediction(
        self,
        id: str | None,
        observable: str,
        predicted: object,
        *,
        tier: ConfidenceTier | str = ConfidenceTier.FULLY_SPECIFIED,
        status: PredictionStatus | str = PredictionStatus.PENDING,
        evidence_kind: EvidenceKind | str | None = None,
        measurement_regime: MeasurementRegime | str = MeasurementRegime.MEASURED,
        specification: str | None = None,
        derivation: str | None = None,
        hypothesis_ids: Iterable[str] | None = None,
        tests_assumptions: Iterable[str] | None = None,
        conditional_on: Iterable[str] | None = None,
        analyses: Iterable[str] | None = None,
        independence_group: str | None = None,
        correlation_tags: Iterable[str] | None = None,
        predicted_uncertainty: object | None = None,
        observed: object | None = None,
        observed_uncertainty: object | None = None,
        observed_bound: object | None = None,
        free_params: int | None = None,
        refutation_criteria: str | None = None,
        stress_criteria: str | None = None,
        supersedes: str | None = None,
        adjudication_rationale: AdjudicationRationale | Mapping[str, object] | str | None = None,
        benchmark_source: str | None = None,
        source: str | None = None,
        notes: str | None = None,
        created: date | str | None = None,
        tags: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Prediction]:
        """Register a testable consequence of one or more hypotheses.

        Without an ``evidence_kind`` it counts as a novel prediction. An
        agent has to say which it is.
        """
        return self.register(
            "prediction",
            dry_run=dry_run,
            id=id,
            observable=observable,
            predicted=predicted,
            tier=tier,
            status=status,
            evidence_kind=evidence_kind,
            measurement_regime=measurement_regime,
            specification=specification,
            derivation=derivation,
            hypothesis_ids=listed(hypothesis_ids),
            tests_assumptions=listed(tests_assumptions),
            conditional_on=listed(conditional_on),
            analyses=listed(analyses),
            independence_group=independence_group,
            correlation_tags=listed(correlation_tags),
            predicted_uncertainty=predicted_uncertainty,
            observed=observed,
            observed_uncertainty=observed_uncertainty,
            observed_bound=observed_bound,
            free_params=free_params,
            refutation_criteria=refutation_criteria,
            stress_criteria=stress_criteria,
            supersedes=supersedes,
            adjudication_rationale=adjudication_rationale,
            benchmark_source=benchmark_source,
            source=source,
            notes=notes,
            created=created,
            tags=listed(tags),
        )

    def get_prediction(self, identifier: str) -> ClientResult[Prediction]:
        return self.get("prediction", identifier)

    def list_predictions(self, **filters: object) -> ClientResult[list[Prediction]]:
        return self.list("prediction", **filters)

    def set_prediction(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Prediction]:
        return self.set("prediction", identifier, dry_run=dry_run, **payload)

    def transition_prediction(
        self,
        identifier: str,
        new_status: PredictionStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Prediction]:
        return self.transition("prediction", identifier, new_status, dry_run=dry_run)

    def remove_prediction(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Prediction]:
        return self.remove("prediction", identifier, dry_run=dry_run)

    # ── Analysis ─────────────────────────────────────────────────────

    def register_analysis(
        self,
        id: str | None,
        *,
        command: str | None = None,
        path: str | None = None,
        uses_parameters: Iterable[str] | None = None,
        notes: str | None = None,
        last_result: object | None = None,
        last_result_sha: str | None = None,
        last_result_date: date | str | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Analysis]:
        """Register a piece of analytical work.

        Record what it produced with ``record_run`` or ``record_analysis_result``.
        """
        return self.register(
            "analysis",
            dry_run=dry_run,
            id=id,
            command=command,
            path=path,
            uses_parameters=listed(uses_parameters),
            notes=notes,
            last_result=last_result,
            last_result_sha=last_result_sha,
            last_result_date=last_result_date,
        )

    def get_analysis(self, identifier: str) -> ClientResult[Analysis]:
        return self.get("analysis", identifier)

    def list_analyses(self, **filters: object) -> ClientResult[list[Analysis]]:
        return self.list("analysis", **filters)

    def set_analysis(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Analysis]:
        return self.set("analysis", identifier, dry_run=dry_run, **payload)

    def remove_analysis(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Analysis]:
        return self.remove("analysis", identifier, dry_run=dry_run)

    # ── Observation ──────────────────────────────────────────────────

    def register_observation(
        self,
        id: str | None,
        description: str,
        value: object = None,
        date: date | str | None = None,
        *,
        status: ObservationStatus | str = ObservationStatus.PRELIMINARY,
        uncertainty: object | None = None,
        systematic_uncertainty: object | None = None,
        methodology: str | None = None,
        experiment: str | None = None,
        predictions: Iterable[str] | None = None,
        related_hypotheses: Iterable[str] | None = None,
        related_assumptions: Iterable[str] | None = None,
        source: str | None = None,
        source_read: SourceRead | str | None = None,
        notes: str | None = None,
        tags: Iterable[str] | None = None,
        recorded_by: str | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Observation]:
        """Register an empirical observation or measurement, made today unless dated.

        Something a paper says goes here too, with the paper as ``source`` and how
        far you read it in ``source_read``. It needs no ``value`` if the paper gives none.
        """
        return self.register(
            "observation",
            dry_run=dry_run,
            id=id,
            description=description,
            value=value,
            date=date,
            status=status,
            uncertainty=uncertainty,
            systematic_uncertainty=systematic_uncertainty,
            methodology=methodology,
            experiment=experiment,
            predictions=listed(predictions),
            related_hypotheses=listed(related_hypotheses),
            related_assumptions=listed(related_assumptions),
            source=source,
            source_read=source_read,
            notes=notes,
            tags=listed(tags),
            recorded_by=recorded_by,
        )

    def get_observation(self, identifier: str) -> ClientResult[Observation]:
        return self.get("observation", identifier)

    def list_observations(self, **filters: object) -> ClientResult[list[Observation]]:
        return self.list("observation", **filters)

    def set_observation(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Observation]:
        return self.set("observation", identifier, dry_run=dry_run, **payload)

    def transition_observation(
        self,
        identifier: str,
        new_status: ObservationStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Observation]:
        return self.transition("observation", identifier, new_status, dry_run=dry_run)

    def remove_observation(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Observation]:
        return self.remove("observation", identifier, dry_run=dry_run)

    # ── Experiment ───────────────────────────────────────────────────

    def register_experiment(
        self,
        id: str | None,
        title: str,
        *,
        status: ExperimentStatus | str | None = None,
        protocol: str | None = None,
        predictions_tested: Iterable[str] | None = None,
        assumptions_tested: Iterable[str] | None = None,
        replicate_of: str | None = None,
        instrument: str | None = None,
        conditions: str | None = None,
        date: date | str | None = None,
        source: str | None = None,
        notes: str | None = None,
        tags: Iterable[str] | None = None,
        dry_run: bool = False,
    ) -> ClientResult[Experiment]:
        """Register a physical experiment, planned or performed."""
        return self.register(
            "experiment",
            dry_run=dry_run,
            id=id,
            title=title,
            status=status,
            protocol=protocol,
            predictions_tested=listed(predictions_tested),
            assumptions_tested=listed(assumptions_tested),
            replicate_of=replicate_of,
            instrument=instrument,
            conditions=conditions,
            date=date,
            source=source,
            notes=notes,
            tags=listed(tags),
        )

    def get_experiment(self, identifier: str) -> ClientResult[Experiment]:
        return self.get("experiment", identifier)

    def list_experiments(self, **filters: object) -> ClientResult[list[Experiment]]:
        return self.list("experiment", **filters)

    def set_experiment(
        self, identifier: str, *, dry_run: bool = False, **payload: object
    ) -> ClientResult[Experiment]:
        return self.set("experiment", identifier, dry_run=dry_run, **payload)

    def transition_experiment(
        self,
        identifier: str,
        new_status: ExperimentStatus | str,
        *,
        dry_run: bool = False,
    ) -> ClientResult[Experiment]:
        return self.transition("experiment", identifier, new_status, dry_run=dry_run)

    def remove_experiment(self, identifier: str, *, dry_run: bool = False) -> ClientResult[Experiment]:
        return self.remove("experiment", identifier, dry_run=dry_run)


__all__ = ["_EpistemeClientHypothesisHelpers"]
