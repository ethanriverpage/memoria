"""The database of runs, separate from the messages."""

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from viewer.private import make_private_file

QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
INTERRUPTED = "interrupted"
# Only for checks: Immich was asked, whatever it said
FINISHED = "finished"

# Kinds of checks
ARCHIVE = "archive"  # Whether the files are in Immich
COPIES = "copies"  # Which of them Immich has several times. Can move the extra ones

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK (state IN (
        'queued', 'running', 'succeeded', 'failed', 'cancelled', 'interrupted'
    )),
    exports TEXT NOT NULL,
    upload INTEGER NOT NULL,
    output TEXT NOT NULL,
    upload_of TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    cancel_requested_at TEXT,
    pid INTEGER,
    reason TEXT,
    upload_result TEXT CHECK (upload_result IN (
        'not_requested', 'complete', 'incomplete', 'not_attempted'
    )),
    upload_reason TEXT,
    events_end INTEGER,
    progress TEXT
);
CREATE INDEX IF NOT EXISTS runs_state ON runs (state);
-- Comparisons of the files of an output with Immich. They never change a run.
CREATE TABLE IF NOT EXISTS checks (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    run_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'queued', 'running', 'finished', 'failed', 'cancelled', 'interrupted'
    )),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    cancel_requested_at TEXT,
    pid INTEGER,
    reason TEXT,
    status TEXT CHECK (status IN ('complete', 'missing', 'unchecked')),
    counts TEXT
);
CREATE INDEX IF NOT EXISTS checks_run ON checks (run_id);
-- The files that the last check of an output with a result didn't find
CREATE TABLE IF NOT EXISTS check_files (
    run_id TEXT PRIMARY KEY,
    check_id TEXT NOT NULL,
    files TEXT NOT NULL
);
"""

# Columns of runs that were added since the first version. Each part of a run has a
# result of its own: state is that of processing, or of the import if there is only that
_ADDED_COLUMNS = {
    "upload_of": "TEXT",
    "process": "INTEGER NOT NULL DEFAULT 1",
    "process_started_at": "TEXT",
    "messages": "INTEGER NOT NULL DEFAULT 0",
    "replace_messages": "INTEGER NOT NULL DEFAULT 0",
    "messages_state": "TEXT CHECK (messages_state IN ("
    "'queued', 'running', 'succeeded', 'failed', 'cancelled', 'interrupted'))",
    "messages_reason": "TEXT",
    "messages_started_at": "TEXT",
    "messages_finished_at": "TEXT",
    "messages_result": "TEXT",
    "from_command_line": "INTEGER NOT NULL DEFAULT 0",
    "command_output": "TEXT",
}

_ADDED_CHECK_COLUMNS = {
    "kind": f"TEXT NOT NULL DEFAULT '{ARCHIVE}'",
    "expected": "INTEGER",
}


@dataclass(frozen=True)
class Run:
    """A run as it is stored."""

    number: int
    id: str
    state: str
    exports: List[str]
    upload: bool
    output: str  # Name of the folder in the folder for output
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    cancel_requested_at: Optional[str] = None
    pid: Optional[int] = None
    reason: Optional[str] = None
    upload_result: Optional[str] = None
    upload_reason: Optional[str] = None
    events_end: Optional[int] = None  # Position in the events where the run ended
    progress: Optional[Dict[str, Any]] = None
    # ID of the run whose output is uploaded again. Its own if it uploads videos that
    # got a Snapchat overlay on the site, which have no folder in the output
    upload_of: Optional[str] = None
    process: bool = True  # Also for a run that only uploads
    process_started_at: Optional[str] = None  # None in runs from before imports
    messages: bool = False  # Whether to add the messages to the site
    replace_messages: bool = False  # Whether to delete all others first
    messages_state: Optional[str] = None
    messages_reason: Optional[str] = None
    messages_started_at: Optional[str] = None
    messages_finished_at: Optional[str] = None
    messages_result: Optional[Dict[str, Any]] = None  # Counts, and maybe an error
    from_command_line: bool = False  # The site only lists it
    # Whole path of the output folder of such a run, if known. Others can use it as well,
    # so nothing in it is certain to be from this run
    command_output: Optional[str] = None

    @property
    def is_over(self) -> bool:
        return self.state not in (QUEUED, RUNNING)

    @property
    def is_matched(self) -> bool:
        """Whether it uploads videos that got an overlay on the site."""
        return self.upload_of == self.id

    @property
    def is_importing(self) -> bool:
        """Whether the messages are being added, or will be."""
        return self.messages_state in (QUEUED, RUNNING)


@dataclass(frozen=True)
class Check:
    """A check as it is stored."""

    number: int
    id: str
    run_id: str  # The run that made the output, also if that was uploaded again
    state: str
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    cancel_requested_at: Optional[str] = None
    pid: Optional[int] = None
    reason: Optional[str] = None
    status: Optional[str] = None  # Only if finished
    counts: Optional[Dict[str, Any]] = None  # None if nothing is known about any file
    kind: str = ARCHIVE
    expected: Optional[int] = None  # Copies to move to the trash. None only looks

    @property
    def is_over(self) -> bool:
        return self.state not in (QUEUED, RUNNING)


def utc_now() -> datetime:
    """Return the current time in UTC."""
    return datetime.now(timezone.utc)


def format_time(time: datetime) -> str:
    """Return a time the way it is stored, so that times can be sorted."""
    if time.tzinfo is None:  # As in databases of older versions
        time = time.replace(tzinfo=timezone.utc)
    return time.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def now() -> str:
    """Return the current time in UTC, the way it is stored."""
    return format_time(utc_now())


def _encode(values: Dict[str, Any]) -> Dict[str, Any]:
    """Return values of columns the way they are stored."""
    return {
        name: json.dumps(value)
        if name in ("progress", "messages_result") and value is not None
        else value
        for name, value in values.items()
    }


class RunStore:
    """Reads and writes runs. Can be used from several threads."""

    def __init__(self, path: Path):
        make_private_file(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        for table, added in (("runs", _ADDED_COLUMNS), ("checks", _ADDED_CHECK_COLUMNS)):
            rows = self._db.execute(f"PRAGMA table_info({table})")
            columns = {row["name"] for row in rows}
            for name, definition in added.items():
                if name not in columns:
                    self._db.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
                    )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add(
        self,
        id: str,
        exports: List[str],
        upload: bool,
        output: str,
        upload_of: Optional[str] = None,
        **values: Any,
    ) -> Run:
        """Add a run to the end of the queue. values are for other columns.

        With another state than QUEUED among them, it is only listed.
        """
        columns = {
            "id": id,
            "state": QUEUED,
            "exports": json.dumps(exports),
            "upload": upload,
            "output": output,
            "upload_of": upload_of,
            "created_at": now(),
            **_encode(values),
        }
        with self._lock:
            self._insert(columns)
            run = self.get(id)
            assert run is not None
            return run

    def _insert(self, columns: Dict[str, Any]) -> None:
        self._db.execute(
            f"INSERT INTO runs ({', '.join(columns)})"
            f" VALUES ({', '.join('?' * len(columns))})",
            tuple(columns.values()),
        )

    def update(self, id: str, **values: Any) -> None:
        """Change columns of a run."""
        values = _encode(values)
        columns = ", ".join(f"{name} = ?" for name in values)
        with self._lock:
            self._db.execute(
                f"UPDATE runs SET {columns} WHERE id = ?", (*values.values(), id)
            )

    def get(self, id: str) -> Optional[Run]:
        runs = self._select("WHERE id = ?", id)
        return runs[0] if runs else None

    def active(self) -> List[Run]:
        """List the runs that are not over, in the order they run."""
        return self._select(
            "WHERE state IN (?, ?) ORDER BY state = ? DESC, number",
            QUEUED,
            RUNNING,
            RUNNING,
        )

    def last_upload_of(self, id: str) -> Optional[Run]:
        """Return the newest run that uploads the output of a run again."""
        runs = self._select("WHERE upload_of = ? ORDER BY number DESC LIMIT 1", id)
        return runs[0] if runs else None

    def recent(self, limit: int, before: Optional[int] = None) -> List[Run]:
        """List runs, newest first. before is the number of a run."""
        # Earlier imports were added later than they ran
        order = "ORDER BY created_at DESC, number DESC LIMIT ?"
        if before is None:
            return self._select(order, limit)
        return self._select(
            "WHERE (created_at, number) <"
            f" (SELECT created_at, number FROM runs WHERE number = ?) {order}",
            before,
            limit,
        )

    def with_output(self) -> List[Run]:
        """List the runs that made an output of their own, oldest first."""
        return self._select(
            "WHERE (output != '' OR command_output IS NOT NULL) AND upload_of IS NULL"
            " ORDER BY number"
        )

    def importing(self) -> List[Run]:
        """List the runs that add messages now or later, in the order they run."""
        return [run for run in self.active() if run.is_importing]

    def last_import(self) -> Optional[Run]:
        """Return the run whose import ended last."""
        runs = self._select(
            "WHERE messages_finished_at IS NOT NULL"
            " ORDER BY messages_finished_at DESC LIMIT 1"
        )
        return runs[0] if runs else None

    def runs_of(self, id: str) -> List[Run]:
        """List the run that made an output, and those that uploaded it again."""
        return self._select("WHERE id = ? OR upload_of = ? ORDER BY number", id, id)

    def add_check(
        self, id: str, run_id: str, kind: str = ARCHIVE, expected: Optional[int] = None
    ) -> Check:
        """Add a check to the end of the queue."""
        with self._lock:
            self._db.execute(
                "INSERT INTO checks (id, run_id, state, created_at, kind, expected)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (id, run_id, QUEUED, now(), kind, expected),
            )
            return self._select_checks("WHERE id = ?", id)[0]

    def update_check(self, id: str, **values: Any) -> None:
        """Change columns of a check."""
        if values.get("counts") is not None:
            values["counts"] = json.dumps(values["counts"])
        columns = ", ".join(f"{name} = ?" for name in values)
        with self._lock:
            self._db.execute(
                f"UPDATE checks SET {columns} WHERE id = ?", (*values.values(), id)
            )

    def set_check_files(self, check: Check, files: Dict[str, List[str]]) -> None:
        """Store the names of files by kind, in place of those of earlier checks."""
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO check_files VALUES (?, ?, ?)",
                (check.run_id, check.id, json.dumps(files)),
            )

    def has_check_files(self, check_id: str) -> bool:
        """Whether the names of the files of a check are known."""
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM check_files WHERE check_id = ?", (check_id,)
            ).fetchone()
        return row is not None

    def check_files(self, check_id: str) -> Dict[str, List[str]]:
        """Return the names of the files of a check by kind."""
        with self._lock:
            row = self._db.execute(
                "SELECT files FROM check_files WHERE check_id = ?", (check_id,)
            ).fetchone()
        return json.loads(row["files"]) if row else {}

    def active_checks(self) -> List[Check]:
        """List the checks that are not over, in the order they run."""
        return self._select_checks(
            "WHERE state IN (?, ?) ORDER BY state = ? DESC, number",
            QUEUED,
            RUNNING,
            RUNNING,
        )

    def last_check(
        self, run_id: str, with_counts: bool = False, kind: str = ARCHIVE
    ) -> Optional[Check]:
        """Return the newest check of an output.

        Args:
            run_id: The run that made the output.
            with_counts: Only consider checks that found something out.
            kind: Only consider checks of this kind.
        """
        known = " AND counts IS NOT NULL" if with_counts else ""
        checks = self._select_checks(
            f"WHERE run_id = ? AND kind = ?{known} ORDER BY number DESC LIMIT 1",
            run_id,
            kind,
        )
        return checks[0] if checks else None

    def _select_checks(self, rest: str, *values: Any) -> List[Check]:
        with self._lock:
            rows = self._db.execute(f"SELECT * FROM checks {rest}", values).fetchall()
        return [
            Check(**{**row, "counts": json.loads(row["counts"] or "null")})
            for row in map(dict, rows)
        ]

    def last_by_export(self, part: str = "process") -> Dict[str, Run]:
        """Return the newest run of every export.

        Args:
            part: Only consider runs with this part: "process" or "messages".
        """
        assert part in ("process", "messages")
        with self._lock:
            # SQLite takes the other columns from the row with the maximum
            rows = self._db.execute(
                "SELECT name.value AS export, number,"
                " MAX(printf('%s %012d', created_at, number))"
                f" FROM runs, json_each(runs.exports) AS name WHERE {part}"
                " GROUP BY name.value"
            ).fetchall()
            numbers = {row["export"]: row["number"] for row in rows}
            runs = {
                run.number: run
                for run in self._select(
                    "WHERE number IN (SELECT value FROM json_each(?))",
                    json.dumps(sorted(set(numbers.values()))),
                )
            }
        return {export: runs[number] for export, number in numbers.items()}

    def _select(self, rest: str, *values: Any) -> List[Run]:
        with self._lock:
            rows = self._db.execute(f"SELECT * FROM runs {rest}", values).fetchall()
        runs = []
        for row in rows:
            columns = dict(row)
            columns["exports"] = json.loads(columns["exports"])
            for name in (
                "upload",
                "process",
                "messages",
                "replace_messages",
                "from_command_line",
            ):
                columns[name] = bool(columns[name])
            for name in ("progress", "messages_result"):
                if columns[name]:
                    columns[name] = json.loads(columns[name])
            runs.append(Run(**columns))
        return runs
