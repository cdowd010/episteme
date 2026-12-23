"""IDs for entities that are registered without one."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import re

_NUMBERED = re.compile(r"(.*\D)(\d+)")


def next_id(taken: Iterable[str], prefix: str) -> str:
    """Return the next free ID, continuing the numbering that is in use.

    Args:
        taken: The IDs of the entities there are.
        prefix: What to begin with if none of them ends in a number.

    Returns:
        str: For example ``"H-013"`` after ``"H-012"``, and ``"H-001"`` if
            there is nothing to continue.
    """
    numbered = [match.groups() for match in map(_NUMBERED.fullmatch, taken) if match]
    if not numbered:
        return f"{prefix}-001"
    [(common, _)] = Counter(start for start, _ in numbered).most_common(1)
    digits = [number for start, number in numbered if start == common]
    return f"{common}{max(map(int, digits)) + 1:0{max(map(len, digits))}d}"


__all__ = ["next_id"]
