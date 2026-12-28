"""Locks between the processes that use a data folder.

They belong to an open file, so they end with their process, however that ends.
"""

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Iterator

from viewer.private import make_private_file

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

SITE_LOCK = "site.lock"

_memory_lock = threading.Lock()  # For a database that has no file


class Locked(Exception):
    """Another process has the lock. job says what it does, if that is known."""

    def __init__(self, job: str = ""):
        super().__init__(job)
        self.job = job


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


@contextmanager
def database_job(database: Path, job: str) -> Iterator[None]:
    """Reserve the messages for one job, such as an import, during a block.

    Args:
        database: File with the messages. Other processes can go on reading it.
        job: Name for the others that want to do something meanwhile.

    Raises:
        Locked: If another job runs, in this process or another one
    """
    if str(database) == ":memory:":
        if not _memory_lock.acquire(blocking=False):
            raise Locked
        try:
            yield
        finally:
            _memory_lock.release()
        return
    path = Path(f"{database}.lock")
    make_private_file(path)
    with open(path, "r+b") as file:
        try:
            _lock(file, shared=False)
        except Locked:
            # The first byte can't be read on Windows, as that is what is locked
            file.seek(1)
            raise Locked(file.read(100).decode(errors="replace")) from None
        file.truncate(0)
        file.write(b" " + job.encode())
        file.flush()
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
