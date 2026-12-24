"""What a prediction claims, in a form that can be checked against the outcome.

A prediction can be a number, with or without an uncertainty, true or false,
or a range:

    {"below": 0.03}
    {"at_least": 0.8}
    {"at_least": 0.1, "at_most": 0.2}     # also written {"between": [0.1, 0.2]}

``below`` and ``above`` leave the bound itself out, ``at_most`` and
``at_least`` take it in. Short forms are read as well, such as ``"< 0.03"``,
``"at least 0.8"``, ``"0.1 to 0.2"`` and ``"0.15 ± 0.01"``.

Anything else, such as a sentence, is kept as it is. No verdict can then be
checked against it.

Pure functions. No I/O.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from math import isclose
import re
from typing import TYPE_CHECKING

from .evidence import as_number, deviation, standing_observations
from .model import Prediction

if TYPE_CHECKING:
    from .ports import EpistemicGraphPort

FAR = 3.0
"""Distance, in combined uncertainties, beyond which numbers disagree."""

NEAR = 2.0
"""Distance, in combined uncertainties, within which numbers agree."""

LOWER = {"above": ">", "at_least": "≥"}
"""The ways a range can be bounded from below, and their symbols."""

UPPER = {"below": "<", "at_most": "≤"}
"""The ways a range can be bounded from above, and their symbols."""

_ROUNDING = 0.01
"""Relative difference allowed between an observation and a quoted value."""

_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"

_SYMBOLS = {
    "<": "below", "<=": "at_most", "=<": "at_most", "≤": "at_most",
    ">": "above", ">=": "at_least", "=>": "at_least", "≥": "at_least",
}

_WORDS = {
    "below": "below", "under": "below", "less than": "below", "lower than": "below",
    "smaller than": "below", "fewer than": "below",
    "at most": "at_most", "no more than": "at_most", "not more than": "at_most",
    "up to": "at_most",
    "above": "above", "over": "above", "more than": "above", "greater than": "above",
    "higher than": "above", "larger than": "above",
    "at least": "at_least", "no less than": "at_least", "not less than": "at_least",
}

_BOUND = re.compile(
    rf"^({'|'.join(map(re.escape, sorted([*_SYMBOLS, *_WORDS], key=len, reverse=True)))})"
    rf"\s*({_NUMBER})$",
    re.IGNORECASE,
)
_SPAN = re.compile(
    rf"^(?:between\s+({_NUMBER})\s+and\s+({_NUMBER})"
    rf"|(?:from\s+)?({_NUMBER})\s*(?:\bto\b|–|—)\s*({_NUMBER})"
    rf"|\[\s*({_NUMBER})\s*,\s*({_NUMBER})\s*\])$",
    re.IGNORECASE,
)
_PLUS_MINUS = re.compile(rf"^({_NUMBER})\s*(?:±|\+/-|\+-)\s*({_NUMBER})$")
_PLAIN = re.compile(rf"^{_NUMBER}$")


@dataclass(frozen=True)
class Reading:
    """A predicted value as it is to be stored.

    Attributes:
        predicted: The value: a number, ``True`` or ``False``, a range, or
            anything else as it was given.
        uncertainty: The uncertainty on it, if any.
        note: How text was read, or that it cannot be checked. ``None`` when
            there is nothing to say.
    """

    predicted: object
    uncertainty: object
    note: str | None = None


@dataclass(frozen=True)
class Outcome:
    """Whether what was observed meets what was predicted.

    Attributes:
        met: ``True`` or ``False``, or ``None`` when it is too close to tell.
        text: What was compared, and how it came out, in a few words.
    """

    met: bool | None
    text: str


def read_predicted(value: object, uncertainty: object = None) -> Reading:
    """Put a predicted value into the form in which it is stored.

    Args:
        value: What was predicted, as it was given.
        uncertainty: The uncertainty given with it, if any.

    Returns:
        Reading: The value to store, and its uncertainty.

    Raises:
        ValueError: If a range is malformed or empty, or given an uncertainty.
    """
    if isinstance(value, str):
        return _read_text(value, uncertainty)
    if isinstance(value, Mapping) and set(value) & {*LOWER, *UPPER, "between"}:
        return Reading(_range(value, uncertainty), None)
    return Reading(value, uncertainty)


def as_range(value: object) -> dict[str, float] | None:
    """Return a stored value as a range, or ``None`` if it is not one."""
    if not isinstance(value, Mapping) or not value or not set(value) <= {*LOWER, *UPPER}:
        return None
    if any(as_number(bound) is None for bound in value.values()):
        return None
    return dict(value)


def checkable(prediction: Prediction) -> bool:
    """Whether a prediction's claim says by itself when it has failed.

    True for a range, for true or false, and for a number with an uncertainty.
    Such a claim needs no ``refutation_criteria`` to be judged.

    Args:
        prediction: The prediction.

    Returns:
        bool: Whether an outcome can be compared with the claim.
    """
    predicted = prediction.predicted
    return (
        as_range(predicted) is not None
        or isinstance(predicted, bool)
        or as_number(predicted) is not None and bool(as_number(prediction.predicted_uncertainty))
    )


def describe_predicted(value: object, uncertainty: object = None) -> str:
    """Say what a prediction claims, in the way people write it.

    Args:
        value: The stored predicted value.
        uncertainty: The uncertainty on it.

    Returns:
        str: For example ``"< 0.03"``, ``"between 0.1 and 0.2"`` or
            ``"0.15 ± 0.01"``.
    """
    span = as_range(value)
    if span is not None:
        if set(span) == {"at_least", "at_most"}:
            return f"between {_show(span['at_least'])} and {_show(span['at_most'])}"
        return " and ".join(
            f"{symbol} {_show(span[name])}"
            for name, symbol in {**LOWER, **UPPER}.items() if name in span
        )
    shown = _show(value)
    return shown if uncertainty is None else f"{shown} ± {_show(uncertainty)}"


def outcome(prediction: Prediction) -> Outcome | None:
    """Compare what was observed with what a prediction claimed.

    A range is met when the observed value lies in it, together with its
    uncertainty. Numbers agree when they are less than ``NEAR`` combined
    uncertainties apart, and disagree when they are more than ``FAR`` apart.

    Args:
        prediction: The prediction, with its ``observed`` value.

    Returns:
        Outcome | None: ``None`` when the two cannot be compared: there is no
            observed value, the claim is text, or numbers come without any
            uncertainty.
    """
    predicted, observed = prediction.predicted, prediction.observed
    span = as_range(predicted)
    if span is not None:
        return _against_range(span, prediction)
    if isinstance(predicted, bool) and isinstance(observed, bool):
        alike = predicted == observed
        return Outcome(
            alike,
            f"predicted {predicted} and observed {observed} are "
            + ("the same" if alike else "opposites"),
        )
    distance = deviation(prediction)
    if distance is None:
        return None
    return Outcome(
        True if distance < NEAR else False if distance > FAR else None,
        f"predicted {describe_predicted(predicted, prediction.predicted_uncertainty)} and "
        f"observed {describe_predicted(observed, prediction.observed_uncertainty)} are "
        f"{distance:.1f} combined uncertainties apart",
    )


def observed_conflict(graph: EpistemicGraphPort, prediction: Prediction) -> str | None:
    """Say how ``observed`` differs from the observations it is drawn from.

    ``observed`` is the value distilled from the observations, so it should
    lie between the lowest and the highest of them, give or take their
    uncertainties and rounding.

    Args:
        graph: The graph holding the observations.
        prediction: The prediction.

    Returns:
        str | None: What the observations say, if ``observed`` lies outside
            them. ``None`` if it does not, or there is nothing to compare.
    """
    observed = as_number(prediction.observed)
    if observed is None:
        return None
    measured = [
        (value, as_number(obs.uncertainty) or 0.0)
        for obs in standing_observations(graph, prediction)
        if (value := as_number(obs.value)) is not None
    ]
    if not measured:
        return None
    rounding = _ROUNDING * max(abs(value) for value, _ in measured)
    low = min(value - uncertainty for value, uncertainty in measured) - rounding
    high = max(value + uncertainty for value, uncertainty in measured) + rounding
    if low <= observed <= high:
        return None
    values = ", ".join(_show(value) for value in sorted(value for value, _ in measured))
    return f"observed is {_show(prediction.observed)}, but the linked observations say {values}"


# ── Private helpers ───────────────────────────────────────────────


def _read_text(text: str, uncertainty: object) -> Reading:
    """Read a predicted value written as text."""
    stripped = " ".join(text.split())
    if _PLAIN.match(stripped):
        number = _number(stripped)
        return Reading(number, uncertainty, f"read {text!r} as the number {_show(number)}")
    found = _PLUS_MINUS.match(stripped)
    if found:
        number, spread = _number(found[1]), _number(found[2])
        if spread < 0:
            raise ValueError(f"An uncertainty cannot be negative: {text!r}")
        if uncertainty is not None and as_number(uncertainty) != spread:
            raise ValueError(
                f"{text!r} gives the uncertainty as {_show(spread)}, but "
                f"predicted_uncertainty is {_show(uncertainty)}. Give it once"
            )
        return Reading(
            number, spread,
            f"read {text!r} as predicted {_show(number)} with predicted_uncertainty {_show(spread)}",
        )
    found = _BOUND.match(stripped)
    if found:
        span = {(_SYMBOLS.get(found[1]) or _WORDS[found[1].lower()]): found[2]}
    elif (found := _SPAN.match(stripped)):
        low, high = (bound for bound in found.groups() if bound is not None)
        span = {"at_least": low, "at_most": high}
    else:
        return Reading(
            text, uncertainty,
            "predicted is text, so no verdict can be checked against it. A number, "
            'true or false, or a range such as {"below": 0.03} can be',
        )
    stored = _range(span, uncertainty)
    return Reading(stored, None, f"read {text!r} as {json.dumps(stored)}")


def _range(value: Mapping[str, object], uncertainty: object) -> dict[str, float]:
    """Check a range and put it in the form in which it is stored."""
    unknown = sorted(set(value) - {*LOWER, *UPPER, "between"})
    if unknown:
        raise ValueError(
            f"A range is given with above, at_least, below, at_most or between, not {unknown}"
        )
    if "between" in value:
        pair = value["between"]
        if len(value) > 1 or not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("Give between on its own, as two numbers: [low, high]")
        value = {"at_least": pair[0], "at_most": pair[1]}
    for side, names in (("lower", LOWER), ("upper", UPPER)):
        if len(set(value) & set(names)) > 1:
            raise ValueError(f"Give one {side} bound: {' or '.join(names)}")
    span: dict[str, float] = {}
    for name, bound in value.items():
        number = _number(bound) if isinstance(bound, str) and _PLAIN.match(bound.strip()) else bound
        if as_number(number) is None:
            raise ValueError(f"The bound {name!r} has to be a number, not {bound!r}")
        span[name] = number
    low_name = next((name for name in LOWER if name in span), None)
    high_name = next((name for name in UPPER if name in span), None)
    if low_name and high_name:
        low, high = span[low_name], span[high_name]
        if low > high or low == high and (low_name == "above" or high_name == "below"):
            raise ValueError(f"Nothing can be {describe_predicted(span)}")
    if uncertainty is not None:
        raise ValueError(
            "A range needs no predicted_uncertainty: its bounds say how far the value may "
            "go. Leave it out, or set it to null"
        )
    return span


def _against_range(span: dict[str, float], prediction: Prediction) -> Outcome | None:
    """Compare an observed value, with its uncertainty, to a range."""
    observed = as_number(prediction.observed)
    if observed is None:
        return None
    spread = as_number(prediction.observed_uncertainty) or 0.0
    low, high = observed - spread, observed + spread
    claim = describe_predicted(span)
    seen = describe_predicted(prediction.observed, prediction.observed_uncertainty)
    if _inside(span, low) and _inside(span, high):
        return Outcome(True, f"observed {seen} is within the predicted {claim}")
    under = (
        "above" in span and _at_most(high, span["above"])
        or "at_least" in span and _below(high, span["at_least"])
    )
    over = (
        "below" in span and _at_most(span["below"], low)
        or "at_most" in span and _below(span["at_most"], low)
    )
    if under or over:
        return Outcome(False, f"observed {seen} is outside the predicted {claim}")
    return Outcome(None, f"observed {seen} is too close to call against the predicted {claim}")


def _inside(span: dict[str, float], value: float) -> bool:
    return (
        ("above" not in span or _below(span["above"], value))
        and ("at_least" not in span or _at_most(span["at_least"], value))
        and ("below" not in span or _below(value, span["below"]))
        and ("at_most" not in span or _at_most(value, span["at_most"]))
    )


def _below(a: float, b: float) -> bool:
    """``a < b``, where values that differ only by rounding count as equal."""
    return a < b and not isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def _at_most(a: float, b: float) -> bool:
    """``a <= b``, where values that differ only by rounding count as equal."""
    return a < b or isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def _number(text: object) -> int | float:
    """Read a number written as text, keeping whole numbers whole."""
    text = str(text).strip()
    return int(text) if re.fullmatch(r"[-+]?\d+", text) else float(text)


def _show(value: object) -> str:
    """Show a value as it was given."""
    return str(value)


__all__ = [
    "FAR",
    "LOWER",
    "NEAR",
    "Outcome",
    "Reading",
    "UPPER",
    "as_range",
    "checkable",
    "describe_predicted",
    "observed_conflict",
    "outcome",
    "read_predicted",
]
