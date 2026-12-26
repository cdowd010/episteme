"""Concrete adapter implementations for epistemic ports.

This package provides filesystem-backed and in-memory implementations of
the protocols declared in ``episteme.epistemic.ports``.

Public surface::

    from episteme.adapters import JsonRepository, SchemaPayloadValidator, JsonlTransactionLog

Dependency rule: adapters → epistemic only.
"""

from ._locking import exclusive_lock
from .exporters import CsvExporter, DirectorySink, JsonExporter
from .files import ProjectFiles
from .json_repository import JsonRepository
from .payload_validator import SchemaPayloadValidator
from .prose import MarkdownProseSync
from .snapshots import JsonSnapshotStore
from .storage import FILES, left_in, open_storage
from .transaction_log import (
    CONFLICT_MARKER,
    BufferedTransactionLog,
    HashChainedTransactionLog,
    JsonlTransactionLog,
)

__all__ = [
    "CONFLICT_MARKER",
    "BufferedTransactionLog",
    "CsvExporter",
    "DirectorySink",
    "FILES",
    "HashChainedTransactionLog",
    "JsonExporter",
    "JsonRepository",
    "JsonSnapshotStore",
    "JsonlTransactionLog",
    "MarkdownProseSync",
    "ProjectFiles",
    "SchemaPayloadValidator",
    "exclusive_lock",
    "left_in",
    "open_storage",
]
