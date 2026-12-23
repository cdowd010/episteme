"""Python client API for Episteme.

This module is the public facade for the Python client surface. Core
client orchestration, typed resource helpers, and result/error types are
kept in narrower private modules.
"""
from __future__ import annotations

from ._client import EpistemeClient, connect
from ._types import ClientResult, EpistemeClientError, SaveConflictError
from .workspace import HistoryError, MergeReport, Workspace
from ..controlplane.gateway import Mutation


__all__ = [
    "ClientResult",
    "EpistemeClient",
    "EpistemeClientError",
    "HistoryError",
    "MergeReport",
    "Mutation",
    "SaveConflictError",
    "Workspace",
    "connect",
]

