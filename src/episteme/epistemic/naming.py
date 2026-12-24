"""IDs for entities that are registered without one.

An ID says what it stands for, taken from the entity's own words: ``H-farm-runoff``
for a hypothesis about farm runoff. People and agents cite IDs all the time, and
one that means something is hard to mix up with another. If the name is taken,
the numbers in the text are added, which often tell the entries of a series
apart. If that is taken too, a short random code is, so that sessions that know
nothing of each other do not hand out the same one.
"""
from __future__ import annotations

from collections.abc import Callable
from random import choices
import re
import unicodedata

_WORDS = 4
_LENGTH = 32
"""The most words in a name, and the most letters they may take up."""

_CODE = "23456789bcdfghjkmnpqrstvwxz"
"""What codes are made of. No vowels, so no words, and nothing that looks like something else."""

_SMALL = frozenset("""
    a about after against all also an and any are as at be because been before being between
    both but by can could did do does during each either for from gave given gives had has
    have how if in into is it its made may might more most much must near no nor not number
    numbers of on only onto or other our out over own per same shall should show shown shows
    so some still such than that the their them then there these they this those through to
    under until up upon use used uses using value values very was we were what when where
    whether which while who whose why will with within without would you your
""".split())
"""Words that say little about what a text is about."""


def plain_words(text: str) -> list[str]:
    """Return the telling words of a text, in lower case and without accents.

    Args:
        text: Such as ``"Farm runoff lowers the oxygen in the lake"``.

    Returns:
        list[str]: Such as ``["farm", "runoff", "lowers", "oxygen", "lake"]``.
            Whole numbers are among them, as in ``"20"``.
    """
    plain = unicodedata.normalize("NFKD", text.replace("ß", "ss"))
    plain = plain.encode("ascii", "ignore").decode().lower().replace("'", "")
    return [
        word for word in re.findall(r"[a-z][a-z0-9]*|(?<![\w.])\d+(?![\w.]*\d)", plain)
        if not (word in _SMALL or (len(word) < 3 and word.isalpha()))
    ]


def name_from(text: str, *, numbers: bool = False) -> str:
    """Return the first telling words of a text, joined by dashes.

    Args:
        text: Such as ``"Farm runoff lowers the oxygen in the lake"``.
        numbers: Whether whole numbers count as words.

    Returns:
        str: Such as ``"farm-runoff-lowers-oxygen"``. Empty if the text has no
            words in Latin letters that tell anything.
    """
    kept: list[str] = []
    for word in plain_words(text):
        if word in kept and not word.isdigit() or word.isdigit() and not numbers:
            continue
        if kept and len("-".join([*kept, word])) > _LENGTH:
            break
        kept.append(word[:_LENGTH])
        if len(kept) == _WORDS:
            break
    return "-".join(kept)


def new_id(prefix: str, text: str, taken: Callable[[str], bool]) -> str:
    """Return a free ID for a new entity.

    Args:
        prefix: What says which kind of entity it is, such as ``"H"``.
        text: What the entity is about.
        taken: Whether there is an entity of that ID.

    Returns:
        str: Such as ``"H-farm-runoff"``, or ``"H-farm-runoff-k7x2"`` if that
            is taken. Only a code if there are no words to go by.
    """
    name = name_from(text)
    for found in dict.fromkeys((name, name_from(text, numbers=True))) if name else ():
        if not taken(f"{prefix}-{found}"):
            return f"{prefix}-{found}"
    start = "-".join(filter(None, (prefix, name)))
    while True:
        found = f"{start}-{''.join(choices(_CODE, k=4))}"
        if not taken(found):
            return found


__all__ = ["name_from", "new_id", "plain_words"]
