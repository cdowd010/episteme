"""Concrete Episteme client and factory helpers.

This module assembles the final ``EpistemeClient`` class from its mixin
bases and exposes the ``connect`` factory used by callers.
"""
from __future__ import annotations

from pathlib import Path

from ._core import _EpistemeClientCore
from ._resources import _EpistemeClientResourceHelpers
from .workspace import Workspace
from ..adapters.payload_validator import SchemaPayloadValidator
from ..adapters.transaction_log import BufferedTransactionLog
from ..controlplane.factory import build_gateway
from ..controlplane.seen import Seen
from ..epistemic.ports import EpistemicGraphPort, GraphRepository


class EpistemeClient(_EpistemeClientResourceHelpers, _EpistemeClientCore):
    """Python client that owns persistence and exposes typed helpers.

    ``EpistemeClient`` is the top-level object a researcher interacts
    with. It is constructed via ``connect()`` rather than directly.

    The class is assembled from two mixin bases:
    - ``_EpistemeClientCore``: lifecycle (save, context manager,
      snapshots) and generic gateway operations (register, get, list, set,
      transition, remove, query, apply).
    - ``_EpistemeClientResourceHelpers``: typed keyword-argument helpers for
      every entity type, delegating to the generic operations above.

    Usage::

        import episteme as ep

        with ep.connect() as client:
            result = client.register_hypothesis(
                id="H-001",
                statement="...",
                type="foundational",
                scope="global",
                refutation_criteria="...",
            )
    """


def connect(
    *,
    repo: GraphRepository | None = None,
    graph: EpistemicGraphPort | None = None,
    workspace: Path | str | None = None,
    agent_id: str | None = None,
    agent_rules: bool = False,
    seen: Seen | None = None,
    raise_on_error: bool = True,
) -> EpistemeClient:
    """Build an ``EpistemeClient``, optionally backed by a repository.

    When called with no arguments from a project workspace, ``connect``
    searches for ``episteme.toml`` in the current directory to derive
    the graph file path, loads the graph, builds the gateway, and returns
    a ready-to-use client.

    Args:
        repo: Optional ``GraphRepository`` implementation. When provided,
            the graph is loaded from the repository on construction.
            Cannot be combined with ``graph``.
        graph: Optional pre-loaded ``EpistemicGraphPort`` instance.
            Used directly; no repository load is performed.
            Cannot be combined with ``repo``.
        workspace: Optional workspace root path. Defaults to the current
            working directory. Only used when neither ``repo`` nor
            ``graph`` is provided.
        agent_id: Who is making the changes, whether a person or an AI
            agent. Recorded in the transaction log, on observations, and on
            adjudications, where it makes self-attestation visible.
        agent_rules: Refuse changes that would mean taking an agent's account
            of its own work on trust, such as rewording a prediction once it
            has evidence. A person gets a warning for the same thing. Always
            on over MCP. Needs an ``agent_id``.
        seen: What the agent has seen of the record, for a server that
            connects anew for each call. A change that would replace anything
            else is refused.
        raise_on_error: Whether to raise ``EpistemeClientError`` when an
            operation fails or is blocked. In a ``with`` block, that also
            means nothing is saved. With ``False``, every operation returns a
            result, and its ``status`` has to be checked.

    Returns:
        EpistemeClient: A fully initialized client ready for use.
    """
    if repo is not None and graph is not None:
        raise ValueError("Cannot supply both 'repo' and 'graph' to connect()")
    if agent_rules and not agent_id:
        raise ValueError("agent_rules needs an agent_id, to know whose work it is")

    log = snapshots = files = None
    if graph is None:
        stored = None
        if repo is None:
            stored = Workspace(workspace or Path.cwd())
            repo, snapshots, files = stored.repo, stored.snapshots, stored.files
        if repo.log is not None:
            log = BufferedTransactionLog(repo.log)
        graph = (stored or repo).load()

    gateway = build_gateway(
        graph,
        payload_validator=SchemaPayloadValidator(),
        transaction_log=log,
        agent_id=agent_id,
        agent_rules=agent_rules,
        seen=seen,
        files=files,
    )
    return EpistemeClient(
        gateway,
        repo=repo,
        transaction_log=log,
        snapshots=snapshots,
        raise_on_error=raise_on_error,
    )


__all__ = ["EpistemeClient", "connect"]
