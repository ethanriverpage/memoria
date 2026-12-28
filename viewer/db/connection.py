"""SQLite database connection management."""

import sqlite3
import os
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from queue import Queue, Empty
from typing import Generator, Optional

from viewer.private import make_private_file

# Database file location - can be overridden
_DATABASE_PATH: Optional[Path] = None

# Import-scoped connection for performance during bulk imports
# Only used by the thread that created it to avoid SQLite thread-safety issues
_import_connection: Optional[sqlite3.Connection] = None
_import_thread_id: Optional[int] = None
_savepoint_counter: int = 0


class ConnectionPool:
    """Thread-safe SQLite connection pool.

    Maintains a pool of reusable database connections to eliminate
    per-request connection open/close overhead.
    """

    def __init__(self, max_size: int = 10):
        """Initialize the connection pool.

        Args:
            max_size: Maximum number of connections in the pool.
        """
        self._pool: Queue[sqlite3.Connection] = Queue(maxsize=max_size)
        self._size = 0
        self._max_size = max_size
        self._lock = threading.Condition()
        self._in_use = 0
        self._paused = False

    def get(self, timeout: float = 5.0) -> sqlite3.Connection:
        """Get a connection from the pool.

        Returns an existing connection if available, or creates a new one
        if the pool hasn't reached max_size. Blocks if pool is exhausted.

        Args:
            timeout: Seconds to wait for a connection if pool is exhausted.

        Returns:
            A configured SQLite connection.

        Raises:
            Empty: If no connection available within timeout.
        """
        with self._lock:
            # Hold new requests while the database file is being replaced
            if not self._lock.wait_for(lambda: not self._paused, timeout=timeout):
                raise Empty
            self._in_use += 1

        try:
            return self._acquire(timeout)
        except BaseException:
            self._release()
            raise

    def _acquire(self, timeout: float) -> sqlite3.Connection:
        """Take an idle connection, or create one if there is room."""
        try:
            return self._pool.get_nowait()
        except Empty:
            with self._lock:
                if self._size < self._max_size:
                    conn = _create_pooled_connection()
                    self._size += 1
                    return conn
            # Pool exhausted, wait for a connection to be returned
            return self._pool.get(timeout=timeout)

    def _release(self) -> None:
        """Record that a caller no longer holds a connection."""
        with self._lock:
            self._in_use -= 1
            self._lock.notify_all()

    def put(self, conn: sqlite3.Connection) -> None:
        """Return a connection to the pool.

        Args:
            conn: The connection to return.
        """
        try:
            # Changes left uncommitted by an error must not reach the next user
            if conn.in_transaction:
                conn.rollback()
            self._pool.put_nowait(conn)
        except Exception:
            # Pool is full, close the connection
            conn.close()
            with self._lock:
                self._size -= 1
        finally:
            self._release()

    @contextmanager
    def exclusive(self, timeout: float = 10.0) -> Generator[None, None, None]:
        """Run a block while no pooled connection is open.

        Waits for connections in use to be returned, closes them all, and
        holds new requests until the block ends. Needed before deleting the
        database file: open connections would keep using the deleted file.

        Args:
            timeout: Seconds to wait for connections in use to be returned.

        Raises:
            TimeoutError: If connections are still in use after timeout.
        """
        with self._lock:
            if self._paused:
                raise TimeoutError("Database is already being replaced")
            self._paused = True

        try:
            with self._lock:
                if not self._lock.wait_for(lambda: self._in_use == 0, timeout=timeout):
                    raise TimeoutError("Database is busy, try again shortly")
            self.close_all()
            yield
        finally:
            with self._lock:
                self._paused = False
                self._lock.notify_all()

    def close_all(self) -> None:
        """Close all connections in the pool."""
        with self._lock:
            while True:
                try:
                    conn = self._pool.get_nowait()
                    conn.close()
                    self._size -= 1
                except Empty:
                    break


# Global connection pool instance
_pool: Optional[ConnectionPool] = None


def get_db_path() -> Path:
    """Get the database file path, creating parent directories if needed."""
    global _DATABASE_PATH

    if _DATABASE_PATH is None:
        # Check for environment variable first
        env_path = os.getenv("DATABASE_PATH")
        if env_path:
            _DATABASE_PATH = Path(env_path)
        else:
            # Default to project root/messages.db
            _DATABASE_PATH = Path("messages.db")

    _DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    return _DATABASE_PATH


def init_database(db_path: Optional[Path] = None) -> None:
    """
    Initialize the database with schema and run migrations.

    Args:
        db_path: Optional path to database file. If provided, sets the global path.
    """
    global _DATABASE_PATH

    if db_path is not None:
        _DATABASE_PATH = db_path

    actual_path = get_db_path()
    schema_path = Path(__file__).parent / "schema.sql"

    if str(actual_path) != ":memory:":
        # SQLite gives its temporary files the same permissions
        make_private_file(actual_path)

    # A sqlite3 connection's own "with" block commits but does not close it
    # An import can be writing, as it goes on while the site restarts
    with closing(sqlite3.connect(actual_path, timeout=60)) as conn:
        # The schema indexes columns that databases from older versions lack
        _add_missing_columns(conn)
        conn.executescript(schema_path.read_text())
        _run_migrations(conn)


def upgrade_schema(conn: sqlite3.Connection) -> None:
    """Bring a database up to date inside the transaction that is already open.

    init_database() commits after each step, this doesn't.
    """
    _add_missing_columns(conn)
    statement = ""
    schema = (Path(__file__).parent / "schema.sql").read_text()
    for line in schema.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            # Settings of the connection can't change during a transaction
            if "PRAGMA" not in statement:
                conn.execute(statement)
            statement = ""
    _run_migrations(conn)


# Columns added since the first version, by table
ADDED_COLUMNS = {
    "contacts": {
        "display_name_source": "TEXT",
        "collapsed_name": "TEXT",
        "photo_source": "TEXT",
    },
    "contact_identities": {"in_weaver": "BOOLEAN NOT NULL DEFAULT FALSE"},
    "conversations": {"export_id": "TEXT REFERENCES exports(id)"},
    "messages": {"export_id": "TEXT REFERENCES exports(id)"},
    "attachments": {"thumbnail_data": "BLOB"},
    "exports": {"exported_at": "TEXT"},
}


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Bring tables made by an older version up to the current schema."""
    for table, columns in ADDED_COLUMNS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if not existing:
            continue  # New database: the schema creates the table
        for column, definition in columns.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.commit()


def _run_migrations(conn: sqlite3.Connection) -> None:
    """Update the contents of a database made by an older version."""
    # Index the messages of a database that predates full-text search. The FTS
    # table reads its rows from messages, so only its docsize table shows
    # whether anything has been indexed.
    indexed = conn.execute("SELECT EXISTS (SELECT 1 FROM messages_fts_docsize)").fetchone()[0]
    has_messages = conn.execute("SELECT EXISTS (SELECT 1 FROM messages)").fetchone()[0]

    if has_messages and not indexed:
        conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
        conn.commit()


def set_import_connection(conn: sqlite3.Connection) -> None:
    """
    Set a connection to be reused during import operations.

    This eliminates connection open/close overhead during bulk imports.
    Call clear_import_connection() when import is complete.

    The connection is thread-bound - only the thread that sets it can use it.
    Other threads will create their own connections.
    """
    global _import_connection, _import_thread_id
    _import_connection = conn
    _import_thread_id = threading.get_ident()


def clear_import_connection() -> None:
    """Clear the import connection after import is complete."""
    global _import_connection, _import_thread_id, _savepoint_counter
    _import_connection = None
    _import_thread_id = None
    _savepoint_counter = 0


def _create_pooled_connection() -> sqlite3.Connection:
    """Create a new connection configured for pool use.

    Uses check_same_thread=False to allow connections to be used
    across different threads (required for connection pooling).
    """
    conn = sqlite3.connect(get_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_connection() -> sqlite3.Connection:
    """Create a new configured database connection.

    Returns a connection with row_factory and foreign_keys enabled.
    Caller is responsible for closing the connection.

    Note: For most use cases, prefer get_connection() which uses
    the connection pool.
    """
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_pool(max_size: int = 10) -> None:
    """Initialize the global connection pool.

    Should be called during application startup after init_database().

    Args:
        max_size: Maximum number of connections in the pool.
    """
    global _pool
    _pool = ConnectionPool(max_size=max_size)


def close_pool() -> None:
    """Close all connections in the pool.

    Should be called during application shutdown.
    """
    global _pool
    if _pool is not None:
        _pool.close_all()
        _pool = None


@contextmanager
def exclusive_database_access(timeout: float = 10.0) -> Generator[None, None, None]:
    """Run a block while no pooled connection is open.

    Use this around replacing the database file. Do not call get_connection()
    inside the block, since pooled connections are held until it ends.
    """
    if _pool is None:
        yield
        return

    with _pool.exclusive(timeout=timeout):
        yield


@contextmanager
def get_connection() -> Generator[sqlite3.Connection, None, None]:
    """Get a database connection from the pool.

    Uses the connection pool if initialized, otherwise falls back to
    creating a new connection. Import connections take priority.
    """
    global _import_connection, _import_thread_id, _pool

    # If import connection is set AND we're in the same thread, reuse it
    if _import_connection is not None and _import_thread_id == threading.get_ident():
        yield _import_connection
        return

    # Use pool if available
    pool = _pool
    if pool is not None:
        conn = pool.get()
        try:
            yield conn
        finally:
            pool.put(conn)
        return

    # Fallback: create a new connection (pool not initialized)
    conn = create_connection()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def get_transaction() -> Generator[sqlite3.Connection, None, None]:
    """Get a database connection with automatic commit/rollback.

    Uses the connection pool if initialized. Import connections use
    savepoints for nested transaction support.
    """
    global _import_connection, _import_thread_id, _savepoint_counter, _pool

    # If import connection is set AND we're in the same thread, use savepoints
    if _import_connection is not None and _import_thread_id == threading.get_ident():
        _savepoint_counter += 1
        savepoint_name = f"sp_{_savepoint_counter}"
        _import_connection.execute(f"SAVEPOINT {savepoint_name}")
        try:
            yield _import_connection
            _import_connection.execute(f"RELEASE SAVEPOINT {savepoint_name}")
        except Exception:
            # Rolling back leaves the savepoint, and its transaction, open
            _import_connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")
            _import_connection.execute(f"RELEASE SAVEPOINT {savepoint_name}")
            raise
        return

    # Use pool if available
    pool = _pool
    if pool is not None:
        conn = pool.get()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            pool.put(conn)
        return

    # Fallback: create a new connection (pool not initialized)
    conn = create_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
