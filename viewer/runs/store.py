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
-- Checks whether the files of an output are in Immich. They never change a run.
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
"""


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
    upload_of: Optional[str] = None  # ID of the run whose output is uploaded again

    @property
    def is_over(self) -> bool:
        return self.state not in (QUEUED, RUNNING)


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
    counts: Optional[Dict[str, int]] = None  # None if nothing is known about any file

    @property
    def is_over(self) -> bool:
        return self.state not in (QUEUED, RUNNING)


def now() -> str:
    """Return the current time in UTC."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RunStore:
    """Reads and writes runs. Can be used from several threads."""

    def __init__(self, path: Path):
        make_private_file(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(runs)")}
        if "upload_of" not in columns:  # From before there was "Upload again"
            self._db.execute("ALTER TABLE runs ADD COLUMN upload_of TEXT")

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
    ) -> Run:
        """Add a run to the end of the queue."""
        with self._lock:
            self._db.execute(
                "INSERT INTO runs"
                " (id, state, exports, upload, output, upload_of, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id, QUEUED, json.dumps(exports), upload, output, upload_of, now()),
            )
            run = self.get(id)
            assert run is not None
            return run

    def update(self, id: str, **values: Any) -> None:
        """Change columns of a run."""
        if values.get("progress") is not None:
            values["progress"] = json.dumps(values["progress"])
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
        """List runs, newest first."""
        if before is None:
            return self._select("ORDER BY number DESC LIMIT ?", limit)
        return self._select(
            "WHERE number < ? ORDER BY number DESC LIMIT ?", before, limit
        )

    def runs_of(self, id: str) -> List[Run]:
        """List the run that made an output, and those that uploaded it again."""
        return self._select("WHERE id = ? OR upload_of = ? ORDER BY number", id, id)

    def add_check(self, id: str, run_id: str) -> Check:
        """Add a check to the end of the queue."""
        with self._lock:
            self._db.execute(
                "INSERT INTO checks (id, run_id, state, created_at) VALUES (?, ?, ?, ?)",
                (id, run_id, QUEUED, now()),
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

    def get_check(self, id: str) -> Optional[Check]:
        checks = self._select_checks("WHERE id = ?", id)
        return checks[0] if checks else None

    def active_checks(self) -> List[Check]:
        """List the checks that are not over, in the order they run."""
        return self._select_checks(
            "WHERE state IN (?, ?) ORDER BY state = ? DESC, number",
            QUEUED,
            RUNNING,
            RUNNING,
        )

    def last_check(self, run_id: str, with_counts: bool = False) -> Optional[Check]:
        """Return the newest check of an output.

        Args:
            run_id: The run that made the output.
            with_counts: Only consider checks that found something out.
        """
        known = " AND counts IS NOT NULL" if with_counts else ""
        checks = self._select_checks(
            f"WHERE run_id = ?{known} ORDER BY number DESC LIMIT 1", run_id
        )
        return checks[0] if checks else None

    def _select_checks(self, rest: str, *values: Any) -> List[Check]:
        with self._lock:
            rows = self._db.execute(f"SELECT * FROM checks {rest}", values).fetchall()
        return [
            Check(**{**row, "counts": json.loads(row["counts"] or "null")})
            for row in map(dict, rows)
        ]

    def without_set_aside(self) -> List[Run]:
        """List finished runs that don't say how many files were set aside."""
        return self._select(
            "WHERE progress IS NOT NULL"
            " AND json_type(progress, '$.files.set_aside') IS NULL"
        )

    def last_by_export(self) -> Dict[str, Run]:
        """Return the newest run of every export."""
        with self._lock:
            rows = self._db.execute(
                "SELECT name.value AS export, MAX(number) AS number"
                " FROM runs, json_each(runs.exports) AS name GROUP BY name.value"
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
            columns["upload"] = bool(columns["upload"])
            if columns["progress"]:
                columns["progress"] = json.loads(columns["progress"])
            runs.append(Run(**columns))
        return runs
