"""Where a project stands, for whichever interface asks."""
from __future__ import annotations

from ..client import EpistemeClient
from ..views.brief import Brief, Reader, brief

_RECENT = 5
"""How many of the latest changes to show."""

_NEWS = 50
"""How many changes to show at most if someone asks for all since a time."""


def where_it_stands(client: EpistemeClient, since: str | None = None) -> Brief:
    """Say where a project stands, with what concerns the client's agent first.

    Args:
        client: The open project.
        since: From which date or time on to tell what changed. By default,
            that is the few latest changes, and for what concerns the agent,
            all since its own last change.

    Raises:
        EpistemeClientError: If ``since`` is neither a date nor a time.
    """
    recent = client.history(since=since, limit=_RECENT if since is None else _NEWS).data
    news = client.gateway.news(since=since).data
    reader = Reader(news["reader"], news["worked_on"], news["items"]) if news["reader"] else None
    return brief(client.gateway.graph, client.validate(), recent, reader=reader)


__all__ = ["where_it_stands"]
