"""Composition root for gateway construction.

``build_gateway`` is the single place that wires an epistemic graph and
optional abstract dependencies (``GraphValidator``, ``PayloadValidator``)
into a ``Gateway``.

Persistence (``GraphRepository``) is NOT wired here. It belongs to
``EpistemeClient``, which owns all persistence decisions.
"""
from __future__ import annotations

from ..epistemic.ports import (
    EpistemicGraphPort, FileVersions, PayloadValidator, TransactionLog,
)
from .gateway import Gateway
from .seen import Seen
from .validate import DomainValidator


def build_gateway(
    graph: EpistemicGraphPort,
    *,
    payload_validator: PayloadValidator | None = None,
    transaction_log: TransactionLog | None = None,
    agent_id: str | None = None,
    agent_rules: bool = False,
    seen: Seen | None = None,
    files: FileVersions | None = None,
) -> Gateway:
    """Construct a ``Gateway`` around an epistemic-graph implementation.

    This is the single composition root for gateway construction.
    Callers supply a pre-loaded (or empty) graph and optionally inject
    dependencies. When ``payload_validator`` is ``None``, no payload
    validation is performed before mutations.

    Args:
        graph: The epistemic graph the gateway will hold.
        payload_validator: Optional payload validator implementation.
            If ``None``, gateway mutations skip schema pre-validation.
        transaction_log: Optional log for committed mutations.
        agent_id: Identity of the person or agent using the gateway.
        agent_rules: Hold the session to the rules in ``agent_rules.py``.
        seen: What the agent has seen of the record (see ``seen.py``).
        files: Where the scripts of the analyses are (see ``scripts.py``).

    Returns:
        Gateway: A ready-to-use gateway owning the given graph.
    """
    return Gateway(
        graph,
        DomainValidator(),
        payload_validator=payload_validator,
        transaction_log=transaction_log,
        agent_id=agent_id,
        agent_rules=agent_rules,
        seen=seen,
        files=files,
    )
