"""Read the SQLite databases of exports without leaving a trace in the export."""

import logging
import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator, List
from urllib.parse import quote

logger = logging.getLogger(__name__)

# Files next to a database that can hold changes it doesn't have yet
_PENDING = ("-wal", "-journal")


def pending_files(db_path: Path) -> List[Path]:
    """List the files next to a database that hold changes for it."""
    found = [db_path.with_name(db_path.name + suffix) for suffix in _PENDING]
    return [path for path in found if path.is_file() and path.stat().st_size]


@contextmanager
def open_readonly(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open the database of an export, whatever characters its path has.

    Read-only connections still create -shm and -wal files next to a database in WAL
    mode. Only "immutable" ones don't, but they ignore changes that are still in the
    -wal file. If there are any, this reads a temporary copy instead.
    """
    pending = pending_files(db_path)
    if not pending:
        uri = f"file:{quote(str(db_path.absolute()))}?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            yield conn
        return

    # Only the user can open a folder made by tempfile
    with tempfile.TemporaryDirectory(prefix="memoria-database-") as folder:
        copy = Path(folder) / db_path.name
        for path in (db_path, *pending):
            # Without the permissions, as SQLite has to write to a copy
            shutil.copyfile(path, copy.with_name(path.name))
        logger.debug("Reading a copy of %s, as it has pending changes", db_path.name)
        with closing(sqlite3.connect(copy)) as conn:
            yield conn
