"""The kinds of storage that tests run on.

PostgreSQL is one of them if ``EPISTEME_TEST_POSTGRES`` holds the URL of a
database to use. Each test gets a schema of its own there, which is dropped
once all have run.
"""
from __future__ import annotations

import hashlib
import os
import uuid

POSTGRES = os.environ.get("EPISTEME_TEST_POSTGRES", "")
DATABASES = ["sqlite", *(["postgresql"] if POSTGRES else [])]
STORAGES = ["files", *DATABASES]

_RUN = uuid.uuid4().hex
SESSIONS = f"episteme_test_{_RUN}"
"""What the connections of this run are called in PostgreSQL."""

_schemas: set[str] = set()


def setting(storage, workspace):
    """Return the setting that keeps a workspace's record in one kind of storage."""
    if storage != "postgresql":
        return storage
    schema = "test_" + hashlib.sha256(f"{_RUN} {workspace}".encode()).hexdigest()[:24]
    _schemas.add(schema)
    joined = "&" if "?" in POSTGRES else "?"
    return f"{POSTGRES}{joined}application_name={SESSIONS}&schema={schema}"


def keep_in(storage, workspace):
    """Set up a workspace whose record is kept in one kind of storage."""
    (workspace / "episteme.toml").write_text(
        f'[episteme]\nstorage = "{setting(storage, workspace)}"\n'
    )


def drop_schemas():
    """Remove what the tests have left in PostgreSQL."""
    if not _schemas:
        return
    import psycopg

    with psycopg.connect(POSTGRES, autocommit=True) as connection:
        for schema in _schemas:
            connection.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
