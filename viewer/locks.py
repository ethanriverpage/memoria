"""Locks between the processes that use a data folder.

They belong to an open file, so they end with their process, however that ends.
"""

from contextlib import contextmanager
from pathlib import Path
from typing import IO, Iterator

from viewer.private import make_private_file

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

SITE_LOCK = "site.lock"


class Locked(Exception):
    """Another process has the lock."""


@contextmanager
def file_lock(path: Path, shared: bool = False) -> Iterator[None]:
    """Hold a lock during a block.

    Args:
        path: File for the lock. It is created if needed, and stays.
        shared: Several processes can share a lock, but not with one that has it alone.
            On Windows, it is never shared.

    Raises:
        Locked: If another process has it
    """
    make_private_file(path)
    with open(path, "r+b") as file:
        _lock(file, shared)
        yield


def _lock(file: IO[bytes], shared: bool) -> None:
    try:
        if fcntl is not None:
            kind = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(file, kind | fcntl.LOCK_NB)
        else:
            import msvcrt

            msvcrt.locking(  # type: ignore[attr-defined]
                file.fileno(), msvcrt.LK_NBLCK, 1  # type: ignore[attr-defined]
            )
    except OSError:
        raise Locked from None
