"""Whether a stored graph is the one that its log leads to."""
from __future__ import annotations

from collections.abc import Iterable, Mapping

from ..epistemic.history import BASELINE, State, graph_state, read_history, state_changes
from ..epistemic.ports import EpistemicGraphPort
from ..epistemic.types import Finding, Severity

_SHOWN = 20
"""How many differences between the graph and the log to list one by one."""


def baseline(graph: EpistemicGraphPort, first: Mapping[str, object]) -> dict[str, object]:
    """Return an entry with the whole graph, for a log that does not lead there.

    Args:
        graph: The graph as it was before ``first``.
        first: The entry that is to follow, which says who and when.

    Returns:
        dict[str, object]: The arguments of ``TransactionLog.append``.
    """
    return {
        "operation": BASELINE, "identifier": "graph", "resource_type": "graph",
        "agent_id": first.get("agent_id"), "timestamp": first.get("timestamp"),
        "changes": state_changes({}, graph_state(graph)),
    }


def disagreements(
    entries: Iterable[Mapping[str, object]],
    stored: State,
    *,
    graph_name: str,
    log_name: str,
    advice: str,
) -> list[Finding]:
    """Compare a stored graph with what its log adds up to.

    Args:
        entries: The log's entries, oldest first.
        stored: The stored graph.
        graph_name: What to call the graph, as the ``source`` of findings.
        log_name: What to call the log.
        advice: What to do about a difference.

    Returns:
        list[Finding]: CRITICAL findings for what differs, which means it was
            not changed through Episteme. None if the log is from before
            changes were logged in full, or cannot be followed (which its own
            ``verify`` reports).
    """
    entries = list(entries)
    if not entries:
        return [Finding(
            Severity.WARNING, log_name,
            "There is no log of how this graph came about, so later changes to the "
            "file cannot be noticed. The next save starts one",
        )] if stored else []
    ends = list(read_history(entries).ends.values())
    if len(ends) != 1 or ends[0] is None:
        return []
    if not stored and ends[0]:
        return [Finding(
            Severity.CRITICAL, graph_name,
            f"The graph is missing or empty, but according to the log it has "
            f"{len(ends[0])} entities. 'episteme reconcile --keep log' brings them back",
        )]
    return [
        Finding(Severity.CRITICAL, graph_name, f"{message}. {advice}")
        for message in _differences(ends[0], stored)
    ]


def _differences(logged: State, stored: State) -> list[str]:
    messages = []
    for key, change in state_changes(logged, stored).items():
        name = key.replace("/", " ", 1)
        if isinstance(change, dict):
            details = "; ".join(
                f"{field} is {_brief(now)}, but {_brief(then)} in the log"
                for field, (then, now) in change.items()
            )
            messages.append(f"{name}: {details}")
        elif change[0] is None:
            messages.append(f"{name} is not in the log")
        else:
            messages.append(f"{name} is in the log, but not in the graph")
    if len(messages) > _SHOWN:
        messages[_SHOWN:] = [f"{len(messages) - _SHOWN} more entities differ from the log"]
    return messages


def _brief(value: object) -> str:
    """Show a value in a few words."""
    if value is None:
        return "empty"
    text = repr(value)
    return text if len(text) <= 60 else f"{text[:57]}..."


__all__ = ["baseline", "disagreements"]
