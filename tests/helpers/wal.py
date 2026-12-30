"""Put iMessage exports into the states that make their databases hard to read."""

import os
import shutil
import sqlite3
from contextlib import contextmanager


def use_wal(export, text=None):
    """Put the database into WAL mode, with a change that is only in the -wal file."""
    database = export / "chat.db"
    writer = sqlite3.connect(database)
    writer.execute("PRAGMA journal_mode = WAL")
    if text is None:
        writer.close()
        assert not (export / "chat.db-wal").exists()
        return
    writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    writer.execute("UPDATE message SET text = ? WHERE ROWID < 50", (text,))
    writer.commit()
    # Closing would move the change into the database, so take copies before that
    wal = export / "copy"
    shutil.copy(export / "chat.db-wal", wal)
    main = export / "main"
    shutil.copy(database, main)
    writer.close()
    os.replace(main, database)
    os.replace(wal, export / "chat.db-wal")
    (export / "chat.db-shm").unlink(missing_ok=True)


@contextmanager
def read_only(export):
    """Take away the permission to write to an export and everything in it."""
    paths = [export, *export.rglob("*")]
    for path in paths:
        path.chmod(0o500 if path.is_dir() else 0o400)
    try:
        yield
    finally:
        for path in paths:
            path.chmod(0o700)
