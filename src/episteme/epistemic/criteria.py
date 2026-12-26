"""What a prediction claims, in a form that can be checked against the outcome.

A prediction can be a number, with or without an uncertainty, true or false,
or a range:

    {"below": 0.03}
    {"at_least": 0.8}
    {"at_least": 0.1, "at_most": 0.2}     # also written {"between": [0.1, 0.2]}

``below`` and ``above`` leave the bound itself out, ``at_most`` and
``at_least`` take it in. Short forms are read as well, such as ``"< 0.03"``,
``"at least 0.8"``, ``"0.1 to 0.2"`` and ``"0.15 ± 0.01"``. What looks like one
of them but cannot be read, such as ``"< 5%"``, is refused: units belong in the
prediction's ``observable``.

Anything else, such as a sentence, is kept as it is. No verdict can then be
checked against it.

An observed value counts together with its uncertainty: it meets ``"< 0.03"``
if all of ``observed ± uncertainty`` lies below 0.03, and fails it if none does.
In between, it is too close to call.

Pure functions. No I/O.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
import json
from math import hypot, isclose, sqrt
import re
from typing import TYPE_CHECKING

from .evidence import as_number, cited_ids, standing_observations
from .model import Observation, Prediction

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

_ROUGHLY = 0.05
"""The same for a value that was rounded to fewer digits."""

_ABOUT = 0.1
"""Relative difference allowed between an uncertainty and a quoted one."""

_POSITIVE = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_NUMBER = rf"[-+]?{_POSITIVE}"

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
    rf"|({_POSITIVE})\s*-\s*({_POSITIVE})"
    rf"|\[\s*({_NUMBER})\s*,\s*({_NUMBER})\s*\])$",
    re.IGNORECASE,
)
_PLUS_MINUS = re.compile(rf"^({_NUMBER})\s*(?:±|\+/-|\+-)\s*({_NUMBER})$")
_PLAIN = re.compile(rf"^{_NUMBER}$")

_COMMA = re.compile(r"\d,\d")
_ROUND_ABOUT = re.compile(rf"^(?:~|≈|∼|about|around|approx\.?|approximately|roughly)\s*({_NUMBER})$", re.I)
_WITH_UNIT = re.compile(r"^(.*\d\.?)(\s*[%‰°]\S*|\s*[^\W\d]\S*(?:\s[^\W\d]\S*)?)$")
"""Something that ends in a number, but for a unit of one or two words."""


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


def describe_observed(observation: Observation) -> str:
    """Say what an observation found, in the way people write it."""
    if observation.value is None:
        return "no value given"
    return describe_predicted(observation.value, observation.uncertainty)


def outcome(prediction: Prediction) -> Outcome | None:
    """Compare what a prediction says was observed with what it claimed (see ``compare``)."""
    return compare(prediction, prediction.observed, prediction.observed_uncertainty)


def compare(prediction: Prediction, observed: object, uncertainty: object) -> Outcome | None:
    """Compare a value with what a prediction claimed.

    A range is met when the observed value lies in it, together with its
    uncertainty. Numbers agree when they are less than ``NEAR`` combined
    uncertainties apart, and disagree when they are more than ``FAR`` apart.

    Args:
        prediction: The prediction.
        observed: The value that was observed.
        uncertainty: The uncertainty on it, if any.

    Returns:
        Outcome | None: ``None`` when the two cannot be compared: there is no
            observed value, the claim is text, or numbers come without any
            uncertainty.
    """
    predicted = prediction.predicted
    span = as_range(predicted)
    if span is not None:
        return _against_range(span, observed, uncertainty)
    if isinstance(predicted, bool) and isinstance(observed, bool):
        alike = predicted == observed
        return Outcome(
            alike,
            f"predicted {predicted} and observed {observed} are "
            + ("the same" if alike else "opposites"),
        )
    distance = _distance(predicted, prediction.predicted_uncertainty, observed, uncertainty)
    if distance is None:
        return None
    return Outcome(
        True if distance < NEAR else False if distance > FAR else None,
        f"predicted {describe_predicted(predicted, prediction.predicted_uncertainty)} and "
        f"observed {describe_predicted(observed, uncertainty)} are "
        f"{distance:.1f} combined uncertainties apart",
    )


def found_again(prediction: Prediction, found: object) -> bool | None:
    """Whether someone who checked a prediction got what its verdict goes by.

    Args:
        prediction: The prediction, with ``observed``.
        found: What they got. It is taken to be as uncertain as ``observed``.

    Returns:
        bool | None: Whether the two agree, but for rounding. ``None`` if they
            cannot be compared.
    """
    if isinstance(found, bool) and isinstance(prediction.observed, bool):
        return found == prediction.observed
    value, observed = as_number(found), as_number(prediction.observed)
    if value is None or observed is None:
        return None
    spread = as_number(prediction.observed_uncertainty) or 0.0
    return abs(value - observed) <= max(_slack(found, observed), NEAR * hypot(spread, spread))


def outcomes(graph: EpistemicGraphPort, prediction: Prediction) -> dict[str, Outcome]:
    """Return what each observation on a prediction says of it, taken by itself.

    Args:
        graph: The graph holding the observations.
        prediction: The prediction.

    Returns:
        dict[str, Outcome]: By the ID of the observation. Without those that
            were retracted, or cannot be compared with the claim.
    """
    found = {
        obs.id: compare(prediction, obs.value, obs.uncertainty)
        for obs in standing_observations(graph, prediction)
    }
    return {oid: result for oid, result in found.items() if result is not None}


def divided(graph: EpistemicGraphPort, prediction: Prediction) -> bool:
    """Whether some of the evidence on a prediction meets the claim, and some fails it."""
    return {True, False} <= {result.met for result in outcomes(graph, prediction).values()}


def observed_conflict(graph: EpistemicGraphPort, prediction: Prediction) -> str | None:
    """Say how what a verdict takes as observed differs from its evidence.

    ``observed`` is distilled from the observations, so it should be what the
    observation says if there is one, one of its values if it has several, and
    lie between the lowest and the highest if there are several observations. The same goes for its uncertainty. Several
    observations may combine to a smaller one, but not to any smaller one,
    and may lie further apart than each of them says.

    Args:
        graph: The graph holding the observations.
        prediction: The prediction.

    Returns:
        str | None: What the observations say, if ``observed`` or
            ``observed_uncertainty`` does not follow from them. ``None`` if
            they do, or there is nothing to compare.
    """
    observed = as_number(prediction.observed)
    if observed is None:
        return None
    evidence = weighed(graph, prediction)
    measured = [
        (as_number(obs.value), as_number(obs.uncertainty) or None)
        for obs in evidence if as_number(obs.value) is not None
    ]
    several = [value for obs in evidence for value in _numbers_in(obs.value)]
    if any(abs(value - observed) <= _slack(prediction.observed, value) for value in several):
        return None
    if not measured and several:
        return f"observed is {_show(prediction.observed)}, but that is no value in the evidence"
    if not measured:
        return None
    said = "the evidence says " + ", ".join(
        describe_predicted(value, uncertainty) for value, uncertainty in sorted(
            measured, key=lambda each: each[0]
        )
    )
    low, high = (pick(value for value, _ in measured) for pick in (min, max))
    slack = _slack(prediction.observed, max(abs(low), abs(high)))
    if not low - slack <= observed <= high + slack:
        return f"observed is {_show(prediction.observed)}, but {said}"

    known = [uncertainty for _, uncertainty in measured if uncertainty]
    if not known:
        return None
    given = as_number(prediction.observed_uncertainty)
    if given is None:
        return f"no observed_uncertainty is given, but {said}"
    widest = max(*known, high - low)
    narrowest = 1 / sqrt(sum(uncertainty ** -2 for uncertainty in known))
    if not (1 - _ABOUT) * narrowest <= given <= (1 + _ABOUT) * widest:
        return f"observed_uncertainty is {_show(prediction.observed_uncertainty)}, but {said}"
    return None


def weighed(graph: EpistemicGraphPort, prediction: Prediction) -> list[Observation]:
    """Return the observations that a verdict on a prediction rests on.

    Those its rationale cites, or all there are if it cites none of them.
    Retracted ones are left out.
    """
    standing = standing_observations(graph, prediction)
    rationale = prediction.adjudication_rationale
    cited = cited_ids(rationale) if rationale is not None else set()
    return [obs for obs in standing if obs.id in cited] or standing


def observed_in(graph: EpistemicGraphPort, prediction: Prediction) -> dict[str, object]:
    """Return what a verdict leaves out that its evidence says.

    Args:
        graph: The graph holding the observations.
        prediction: The prediction, with the verdict on it.

    Returns:
        dict[str, object]: ``observed`` and ``observed_uncertainty``, if they
            are missing and a single observation gives them. Empty otherwise.
    """
    evidence = weighed(graph, prediction)
    if len(evidence) != 1 or prediction.observed_uncertainty is not None:
        return {}
    [only] = evidence
    if prediction.observed is None:
        found = {"observed": only.value, "observed_uncertainty": only.uncertainty}
    elif as_number(prediction.observed) is not None and prediction.observed == only.value:
        found = {"observed_uncertainty": only.uncertainty}
    else:
        return {}
    return {name: value for name, value in found.items() if value is not None}


# ── Private helpers ───────────────────────────────────────────────


def _slack(given: object, measured: float) -> float:
    """Return how far a value, as it was given, may be from what was measured."""
    exponent = Decimal(_show(given)).as_tuple().exponent
    return max(
        _ROUNDING * abs(measured), min(0.5 * 10.0 ** exponent, _ROUGHLY * abs(as_number(given))),
    )


def _numbers_in(value: object) -> list[float]:
    """Return the numbers in a value that is made up of several."""
    parts = (
        value.values() if isinstance(value, Mapping) else value if isinstance(value, list) else ()
    )
    return [
        number for part in parts
        for number in ([as_number(part)] if as_number(part) is not None else _numbers_in(part))
    ]


def _distance(
    predicted: object, predicted_uncertainty: object, observed: object, uncertainty: object
) -> float | None:
    """Return how far two values are apart, in units of their combined uncertainty.

    An uncertainty that is not given counts as zero, so the real distance may
    be smaller. ``None`` if the values are not numbers, or neither has one.
    """
    a, b = as_number(predicted), as_number(observed)
    combined = hypot(as_number(predicted_uncertainty) or 0.0, as_number(uncertainty) or 0.0)
    if a is None or b is None or combined == 0:
        return None
    return abs(a - b) / combined


def _read_text(text: str, uncertainty: object) -> Reading:
    """Read a predicted value written as text."""
    stripped = " ".join(text.replace("\N{MINUS SIGN}", "-").split())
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
    span = None
    if found := _BOUND.match(stripped):
        span = {(_SYMBOLS.get(found[1]) or _WORDS[found[1].lower()]): found[2]}
    elif found := _SPAN.match(stripped):
        low, high = (bound for bound in found.groups() if bound is not None)
        span = {"at_least": low, "at_most": high}
        if found[5] and _number(low) >= _number(high):
            span = None     # such as "2024-06"
    if span is None:
        _refuse_near_miss(text, stripped)
        return Reading(
            text, uncertainty,
            "predicted is text, so no verdict can be checked against it. A number, "
            'true or false, or a range such as {"below": 0.03} can be',
        )
    stored = _range(span, uncertainty)
    return Reading(stored, None, f"read {text!r} as {json.dumps(stored)}")


def _refuse_near_miss(text: str, stripped: str) -> None:
    """Refuse what was meant to be a number or a range, and would be kept as text.

    Raises:
        ValueError: Saying how to write it.
    """
    def readable(candidate: str) -> bool:
        return any(
            form.match(candidate) for form in (_PLAIN, _PLUS_MINUS, _BOUND, _SPAN, _ROUND_ABOUT)
        )

    if _COMMA.search(stripped):
        found = _WITH_UNIT.match(stripped)
        if readable(_COMMA.sub(lambda pair: pair[0].replace(",", "."), found[1] if found else stripped)):
            raise ValueError(
                f"A comma in a number can mean two things: write {text!r} without one"
            )
    if found := _ROUND_ABOUT.match(stripped):
        raise ValueError(
            f"{text!r} does not say how near is near enough: write \"{found[1]} ± ...\", or a range"
        )
    if (found := _WITH_UNIT.match(stripped)) and readable(value := found[1].strip()):
        unit = found[2].strip()
        if _PLAIN.match(value) and found[2] == unit and unit[0] not in "%‰°":
            return      # such as "3D"
        raise ValueError(
            f"Leave the unit out of {text!r}, so that it can be compared: write {value!r}, "
            f"and say in 'observable' that it is in {unit!r}"
        )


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


def _against_range(
    span: dict[str, float], observed: object, uncertainty: object
) -> Outcome | None:
    """Compare an observed value, with its uncertainty, to a range."""
    value, spread = as_number(observed), as_number(uncertainty) or 0.0
    if value is None:
        return None
    low, high = value - spread, value + spread
    claim = describe_predicted(span)
    seen = describe_predicted(observed, uncertainty)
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
    "compare",
    "describe_observed",
    "describe_predicted",
    "divided",
    "found_again",
    "observed_conflict",
    "observed_in",
    "outcome",
    "outcomes",
    "read_predicted",
    "weighed",
]
