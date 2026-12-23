"""An exclusive lock between processes, for files several sessions write to."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import threading
import time

_held = threading.local()


@contextmanager
def exclusive_lock(path: Path) -> Iterator[None]:
    """Hold an exclusive lock associated with ``path`` for the duration.

    Waits for any other holder. The operating system releases the lock if
    the process dies, so a crash cannot leave the file locked. The lock is
    taken on one hidden file per directory, because ``path`` itself gets
    replaced. A thread that holds it may take it again.

    Args:
        path: The file being protected. Its directory is created if needed.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = path.parent.resolve()
    mine: set[Path] = _held.__dict__.setdefault("directories", set())
    if directory in mine:
        yield
        return
    descriptor = os.open(directory / ".lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        _acquire(descriptor)
        mine.add(directory)
        yield
    finally:
        mine.discard(directory)
        os.close(descriptor)   # releases the lock


if os.name == "nt":
    import msvcrt

    def _acquire(descriptor: int) -> None:
        while True:
            try:
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                time.sleep(0.02)
else:
    import fcntl

    def _acquire(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
