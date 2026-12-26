"""What writing a prediction takes that writing other kinds of record does not.

A claim is read from the text it was given as, a verdict takes what was observed
from the evidence it cites, and whoever decides one is told what that asks for.
"""
from __future__ import annotations

from collections.abc import Mapping

from ._gateway_results import Rejected
from ..epistemic.codec import serialize_value
from ..epistemic.criteria import observed_in, read_predicted
from ..epistemic.evidence import ADJUDICATED
from ..epistemic.model import Prediction
from ..epistemic.ports import GraphReader
from ..epistemic.reviews import awaiting_review
from ..epistemic.types import MeasurementRegime, PredictionStatus


def read_claim(
    payload: Mapping[str, object], current: Mapping[str, object]
) -> tuple[dict[str, object], str | None]:
    """Put what a prediction claims into the form in which it is stored.

    Text such as ``"< 0.03"`` becomes a range, and ``"0.15 ± 0.01"`` a number
    with its uncertainty (see ``criteria.read_predicted``).

    Returns:
        tuple: The payload as it is to be applied, and a note on how the
            claim was read, if there is anything to say.

    Raises:
        Rejected: If the claim is malformed, such as an empty range.
    """
    if "predicted" not in payload and "predicted_uncertainty" not in payload:
        return dict(payload), None
    value = payload["predicted"] if "predicted" in payload else current.get("predicted")
    uncertainty = (
        payload["predicted_uncertainty"] if "predicted_uncertainty" in payload
        else current.get("predicted_uncertainty")
    )
    try:
        reading = read_predicted(value, uncertainty)
    except ValueError as exc:
        raise Rejected(str(exc)) from exc
    read = dict(payload)
    if "predicted" in payload or reading.predicted != value:
        read["predicted"] = reading.predicted
    if "predicted_uncertainty" in payload or reading.uncertainty != uncertainty:
        read["predicted_uncertainty"] = reading.uncertainty
    return read, reading.note if "predicted" in payload else None


def read_off_evidence(graph: GraphReader, prediction: Prediction) -> dict[str, object]:
    """Return what a verdict leaves out that the evidence it cites says."""
    if (
        prediction.status not in ADJUDICATED
        or prediction.measurement_regime != MeasurementRegime.MEASURED
    ):
        return {}
    return {
        name: serialize_value(value) for name, value in observed_in(graph, prediction).items()
    }


def asked_by_verdict(graph: GraphReader, prediction: Prediction) -> list[str]:
    """Say what a verdict asks for.

    That is a review by someone else and, if it is a refutation, a look at
    what its hypotheses said would refute them.
    """
    asked = []
    if prediction.status == PredictionStatus.REFUTED and prediction.hypothesis_ids:
        found = (graph.hypotheses.get(hid) for hid in sorted(prediction.hypothesis_ids))
        asked += [
            f"{hypothesis.id} said this would refute it: {hypothesis.refutation_criteria!r}"
            for hypothesis in found if hypothesis is not None and hypothesis.refutation_criteria
        ]
        rationale = prediction.adjudication_rationale
        if not (rationale and rationale.fault):
            asked.append(
                "if what failed is not the hypothesis but the derivation or the test, say so with "
                "`fault` in the adjudication_rationale"
            )
    if awaiting_review(graph, prediction) is not None:
        asked.append("it awaits review by someone else")
    return asked


def became_of(before: GraphReader, after: GraphReader, pid: str) -> str:
    """Say what became of a prediction that another one supersedes."""
    was, now = (graph.predictions[pid].status.value for graph in (before, after))
    if was == now:
        return f"{pid} stays {now}: that verdict is final"
    return f"{pid} was {was} and is {now} now"


__all__ = ["asked_by_verdict", "became_of", "read_claim", "read_off_evidence"]
