"""The kinds of storage that tests run on."""
from __future__ import annotations

DATABASES = ["sqlite"]
STORAGES = ["files", *DATABASES]


def keep_in(storage, workspace):
    """Set up a workspace whose record is kept in one kind of storage."""
    (workspace / "episteme.toml").write_text(f'[episteme]\nstorage = "{storage}"\n')
