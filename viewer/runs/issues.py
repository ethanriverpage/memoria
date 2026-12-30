"""An index of everything that runs couldn't process, for the Issues tab.

The failure reports in the output of runs say what went wrong. Their entries can have the
text of messages, of which only names of files are kept. The same file in several runs is
one issue. It is solved once a later run looked at the same export and accounts for
everything in it, but no longer reports the file.
"""

import hashlib
import json
import logging
import mimetypes
import queue
import re
import sqlite3
import threading
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Any,
    Dict,
    Iterable,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

import magic

from common.dedup.hashing import compute_content_hash
from viewer.runs.errors import RunError
from viewer.runs.problems import describe_reason, find_reports, list_entries, name_file
from viewer.runs.progress import read_checks

logger = logging.getLogger(__name__)

# In the order they are shown
KINDS = ("unmatched_media", "not_accounted", "failed_file", "missing_media")

_VERSION = "1"  # Change it to read all reports again
_SCHEMA = """
CREATE TABLE IF NOT EXISTS issue_sources (
    source TEXT PRIMARY KEY,  -- ID of the run, or "older"
    number INTEGER NOT NULL,  -- Order of the runs
    state TEXT NOT NULL,      -- To see whether the reports changed
    exports TEXT NOT NULL,    -- All exports of the run
    checked TEXT NOT NULL     -- Those where every file is accounted for or reported
);
CREATE TABLE IF NOT EXISTS issues (
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    kind TEXT NOT NULL,
    reason TEXT NOT NULL,
    platform TEXT NOT NULL,
    export TEXT,
    name TEXT,
    folder TEXT,
    path TEXT,
    file_date TEXT,
    size INTEGER,
    media_type TEXT,          -- image, video or audio, if it is one
    is_current INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, key)
);
CREATE INDEX IF NOT EXISTS issues_current ON issues (is_current, kind, reason);
CREATE INDEX IF NOT EXISTS issues_key ON issues (key);
CREATE TABLE IF NOT EXISTS issues_reviewed (
    key TEXT PRIMARY KEY,
    reviewed_at TEXT NOT NULL
);
"""

# Folders with preprocessed exports are named export_processor_hash
_CACHE_NAME = re.compile(
    r"^(.+)_(?:discord|google_chat|google_photos|google_voice|imessage"
    r"|instagram_messages|instagram_public_media|snapchat_memories|snapchat_messages)"
    r"_[0-9a-f]{8}$"
)


class Source(NamedTuple):
    """An output folder whose reports are in the index.

    Attributes:
        id: ID of the run, or "older".
        number: Order of the runs.
        output: The folder.
        exports: Names of the exports that are in it, as far as known.
        events: File with the events of the run.
    """

    id: str
    number: int
    output: Path
    exports: Sequence[str] = ()
    events: Optional[Path] = None


class Filter(NamedTuple):
    """Which issues are meant. None means all."""

    kind: Optional[str] = None
    reason: Optional[str] = None
    platforms: Optional[Sequence[str]] = None
    exports: Optional[Sequence[str]] = None
    run: Optional[str] = None
    reviewed: Optional[bool] = None

    def to_sql(self) -> Tuple[str, List[Any]]:
        """Return a condition for the table of issues, and its values."""
        conditions, values = ["is_current"], []
        for column, value in (("kind", self.kind), ("reason", self.reason)):
            if value is not None:
                conditions.append(f"{column} = ?")
                values.append(value)
        for column, chosen in (("platform", self.platforms), ("export", self.exports)):
            if chosen:
                conditions.append(f"{column} IN (SELECT value FROM json_each(?))")
                values.append(json.dumps(list(chosen)))
        if self.run is not None:
            conditions.append("key IN (SELECT key FROM issues WHERE source = ?)")
            values.append(self.run)
        if self.reviewed is not None:
            is_in = "IN" if self.reviewed else "NOT IN"
            conditions.append(f"key {is_in} (SELECT key FROM issues_reviewed)")
        return " AND ".join(conditions), values


class IssueIndex:
    """Reads the reports in the background, and answers what is in them."""

    def __init__(self, database: Path, exports: Optional[Path]):
        """Prepare the index. Nothing is read before start().

        Args:
            database: File that can be shared with other tables.
            exports: Folder with the exports.
        """
        self._exports = exports.resolve() if exports else None
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            database, check_same_thread=False, isolation_level=None, timeout=30
        )
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._queue: "queue.Queue[Source]" = queue.Queue()
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._stopping.clear()
        self._thread = threading.Thread(target=self._work, name="issues", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop soon. What is left is done at the next start."""
        self._stopping.set()
        if self._thread:
            self._thread.join()
            self._thread = None
        with self._lock:
            self._db.close()

    def add(self, source: Source) -> None:
        """Read the reports of an output, after those that wait already."""
        self._queue.put(source)

    def is_reading(self) -> bool:
        """Whether some reports are not in the index yet."""
        return self._queue.unfinished_tasks > 0

    def _work(self) -> None:
        while not self._stopping.is_set():
            try:
                source = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.read(source)
            except Exception:
                logger.exception("Can't read the reports of an output")
            finally:
                self._queue.task_done()

    # Reading

    def read(self, source: Source) -> None:
        """Take in the reports of an output, in place of what was known of it."""
        if not source.output.is_dir():
            # The folder above is missing as well if a drive isn't connected
            if source.output.parent.is_dir():
                self._store(source, "", [], set())
            return
        reports = sorted(find_reports(source.output))
        checked, unchecked = (
            read_checks(source.events, source.id) if source.events else (set(), set())
        )
        state = self._describe_state(reports, checked - unchecked)
        with self._lock:
            known = self._db.execute(
                "SELECT state FROM issue_sources WHERE source = ?", (source.id,)
            ).fetchone()
        if known and known["state"] == state:
            return
        issues: Dict[str, Dict[str, Any]] = {}
        seen: Dict[str, int] = defaultdict(int)
        for path in reports:
            if self._stopping.is_set():
                return
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
                found = list(self._read_report(path, report, source))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                logger.warning("A failure report can't be read")
                continue
            for identity, is_content, issue in found:
                if not is_content:  # Two messages can lack a file with the same name
                    seen[identity] += 1
                    identity = f"{identity}\0{seen[identity]}"
                key = hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()[
                    :16
                ]
                issues.setdefault(key, {**issue, "key": key})
        self._store(source, state, list(issues.values()), checked - unchecked)

    @staticmethod
    def _describe_state(reports: Iterable[Path], checked: Set[str]) -> str:
        parts = [_VERSION, *sorted(checked)]
        for path in reports:
            status = path.stat()
            parts.append(f"{path}\0{status.st_mtime_ns}\0{status.st_size}")
        text = "\n".join(parts)
        return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()

    def _read_report(
        self, path: Path, report: Dict[str, Any], source: Source
    ) -> Iterator[Tuple[str, bool, Dict[str, Any]]]:
        """Yield what identifies each issue, whether that is its content, and the issue."""
        folder = path.parent.parent
        platform = str(report["processor_name"]).split()[0]
        directory = Path(report["export_directory"])
        for kind, entry in list_entries(report):
            context = entry.get("context") or {}
            if entry.get("reason") == "no_media_files":
                continue  # Not about a file, and normal for some exports
            reason = describe_reason(entry.get("reason"))
            export = self._find_export(directory, entry, source)
            name = name_file(kind, entry, [])
            if kind == "failed_export":
                name = context.get("channel") or context.get("folder")
                kind = "not_accounted" if context.get("folder") else "failed_file"
            stored = self._find_stored(folder, context)
            original = self._find_original(entry, export)
            shown = stored or original
            issue: Dict[str, Any] = {
                "kind": kind,
                "reason": reason,
                "platform": platform,
                "export": export,
                "name": _clean(name),
                "folder": _clean(_find_folder(entry, export, kind)),
                "path": str(shown) if shown else None,
                "file_date": None,
                "size": None,
                "media_type": None,
            }
            content = context.get("content_hash")
            if shown:
                status = shown.stat()
                issue["size"] = status.st_size
                issue["media_type"] = _find_media_type(shown)
                issue["file_date"] = datetime.fromtimestamp(
                    status.st_mtime, timezone.utc
                ).isoformat(timespec="seconds")
                content = content or compute_content_hash(shown)
            if content:
                yield "\0".join((platform, str(content), reason)), True, issue
                continue
            # The details can have text, so only a hash of them is kept
            details = json.dumps(
                entry.get("metadata_entry"), sort_keys=True, default=str
            )
            parts = (platform, export or "", issue["folder"] or "", name or "", details)
            yield "\0".join((*map(str, parts), reason)), False, issue

    @staticmethod
    def _find_export(
        directory: Path, entry: Dict[str, Any], source: Source
    ) -> Optional[str]:
        context = entry.get("context") or {}
        if isinstance(context.get("export"), str):
            return context["export"]
        paths = [str(directory)] + [
            value
            for value in (
                entry.get("file_path"),
                context.get("export_path"),
                context.get("source_path"),
            )
            if isinstance(value, str)
        ]
        for path in paths:
            # The folder of the exports can have the name of an export as well
            for part in reversed(Path(path).parts):
                match = _CACHE_NAME.match(part)
                name = match[1] if match else part
                if name in source.exports:
                    return name
        match = _CACHE_NAME.match(directory.name)
        if match and match[1] != "imessage_consolidated":
            return match[1]
        if len(source.exports) == 1:
            return source.exports[0]
        if source.exports or directory.name.startswith("imessage_consolidated"):
            return None  # One of several
        return directory.name or None

    @staticmethod
    def _find_stored(folder: Path, context: Dict[str, Any]) -> Optional[Path]:
        """Return the copy of a file in issues/, if there is one."""
        for key in ("copied_to", "moved_to"):
            value = context.get(key)
            if isinstance(value, str):
                path = Path(folder, value)
                if path.is_file() and _is_inside(path, folder / "issues"):
                    return path
        return None

    def _find_original(
        self, entry: Dict[str, Any], export: Optional[str]
    ) -> Optional[Path]:
        """Return a file in the exports folder. Runs can see it in another place."""
        value = entry.get("file_path")
        if not (self._exports and export and isinstance(value, str)):
            return None
        parts = Path(value).parts
        if export not in parts:
            return None
        root = self._exports / export
        path = root.joinpath(*parts[parts.index(export) + 1 :])
        return path if path.is_file() and _is_inside(path, root) else None

    def _store(
        self,
        source: Source,
        state: str,
        issues: List[Dict[str, Any]],
        checked: Set[str],
    ) -> None:
        columns = (
            *("key", "kind", "reason", "platform", "export"),
            *("name", "folder", "path", "file_date", "size", "media_type"),
        )
        with self._transaction():
            self._db.execute("DELETE FROM issues WHERE source = ?", (source.id,))
            self._db.execute("DELETE FROM issue_sources WHERE source = ?", (source.id,))
            if state:
                self._db.execute(
                    "INSERT INTO issue_sources VALUES (?, ?, ?, ?, ?)",
                    (
                        source.id,
                        source.number,
                        state,
                        json.dumps(list(source.exports)),
                        json.dumps(sorted(checked)),
                    ),
                )
            self._db.executemany(
                f"INSERT INTO issues (source, {', '.join(columns)})"
                f" VALUES (?{', ?' * len(columns)})",
                [(source.id, *(issue[c] for c in columns)) for issue in issues],
            )
            self._find_current()

    def _find_current(self) -> None:
        """Mark the newest entry of each issue that no later run has solved."""
        self._db.execute("""
            WITH solved AS (
                SELECT name.value AS export, MAX(number) AS number
                FROM issue_sources, json_each(checked) AS name GROUP BY name.value
            ), done AS (
                -- Later runs checked every export of these
                SELECT source FROM issue_sources
                WHERE json_array_length(exports) > 0 AND NOT EXISTS (
                    SELECT 1 FROM json_each(exports) AS name
                    LEFT JOIN solved ON solved.export = name.value
                    WHERE solved.number IS NULL OR solved.number <= issue_sources.number
                )
            ), open AS (
                SELECT issues.rowid AS id, ROW_NUMBER() OVER (
                    PARTITION BY issues.key ORDER BY issue_sources.number DESC
                ) AS place
                FROM issues JOIN issue_sources USING (source)
                LEFT JOIN solved ON solved.export = issues.export
                WHERE (solved.number IS NULL OR issue_sources.number >= solved.number)
                    AND (issues.export IS NOT NULL OR source NOT IN done)
            )
            UPDATE issues SET is_current =
                rowid IN (SELECT id FROM open WHERE place = 1)
            """)

    def _transaction(self) -> "_Transaction":
        return _Transaction(self._lock, self._db)

    # Answers

    def summarize(self, wanted: Filter) -> Dict[str, Any]:
        """Count issues by kind and reason, and list what they can be filtered by."""
        where, values = wanted.to_sql()
        base, base_values = Filter(reviewed=wanted.reviewed, run=wanted.run).to_sql()
        open_where, _ = Filter(reviewed=False).to_sql()
        with self._lock:
            rows = self._db.execute(
                f"SELECT kind, reason, COUNT(*) AS count FROM issues WHERE {where}"
                " GROUP BY kind, reason ORDER BY count DESC, reason",
                values,
            ).fetchall()
            choices = {
                column: [
                    {"name": row[0], "count": row[1]}
                    for row in self._db.execute(
                        f"SELECT {column}, COUNT(*) FROM issues WHERE {base}"
                        f" AND {column} IS NOT NULL GROUP BY {column}"
                        f" ORDER BY {column} COLLATE NOCASE",
                        base_values,
                    )
                ]
                for column in ("platform", "export")
            }
            left = self._db.execute(
                f"SELECT COUNT(*) FROM issues WHERE {open_where}"
            ).fetchone()[0]
        kinds = []
        for kind in KINDS:
            reasons = [
                {"reason": row["reason"], "count": row["count"]}
                for row in rows
                if row["kind"] == kind
            ]
            if reasons:
                total = sum(r["count"] for r in reasons)
                kinds.append({"kind": kind, "total": total, "reasons": reasons})
        return {
            "left": left,
            "total": sum(kind["total"] for kind in kinds),
            "kinds": kinds,
            "platforms": choices["platform"],
            "exports": choices["export"],
            "has_checks": self._has_checks(),
            "unchecked": self._list_unchecked(),
            "is_reading": self.is_reading(),
        }

    def _has_checks(self) -> bool:
        """Whether any export was checked. No issues means nothing without that."""
        with self._lock:
            return bool(
                self._db.execute(
                    "SELECT 1 FROM issue_sources WHERE checked != '[]' LIMIT 1"
                ).fetchone()
            )

    def _list_unchecked(self) -> List[str]:
        """List exports whose files were never all accounted for."""
        with self._lock:
            rows = self._db.execute(
                "SELECT exports, checked FROM issue_sources"
            ).fetchall()
            older = self._db.execute(
                "SELECT DISTINCT export FROM issues WHERE export IS NOT NULL"
            ).fetchall()
        exports = {row["export"] for row in older}
        checked: Set[str] = set()
        for row in rows:
            exports.update(json.loads(row["exports"]))
            checked.update(json.loads(row["checked"]))
        return sorted(exports - checked)

    def list(self, wanted: Filter, limit: int, offset: int) -> Dict[str, Any]:
        """Return a page of issues."""
        where, values = wanted.to_sql()
        with self._lock:
            total = self._db.execute(
                f"SELECT COUNT(*) FROM issues WHERE {where}", values
            ).fetchone()[0]
            rows = self._db.execute(
                "SELECT *, key IN (SELECT key FROM issues_reviewed) AS reviewed"
                f" FROM issues WHERE {where}"
                # What can be shown as a picture goes first
                " ORDER BY coalesce(media_type, '') NOT IN ('image', 'video'),"
                " export, folder, name COLLATE NOCASE, key LIMIT ? OFFSET ?",
                (*values, limit, offset),
            ).fetchall()
        return {
            "total": total,
            "files": [
                {
                    "id": row["key"],
                    "has_file": row["path"] is not None,
                    "reviewed": bool(row["reviewed"]),
                    **{
                        column: row[column]
                        for column in (
                            *("kind", "reason", "platform", "export"),
                            *("name", "folder", "file_date", "size", "media_type"),
                        )
                    },
                }
                for row in rows
            ],
        }

    def file(self, id: str) -> Tuple[Path, str]:
        """Return where the file of an issue is, and its name.

        Raises:
            RunError: If there is none
        """
        with self._lock:
            row = self._db.execute(
                "SELECT source, path, name FROM issues WHERE key = ? AND is_current",
                (id,),
            ).fetchone()
        path = Path(row["path"]) if row and row["path"] else None
        if path is None or not path.is_file():
            raise RunError(404, "FILE_MISSING", "This file is gone.")
        # The path was fine when the report was read, but links can change
        roots = [parent for parent in path.parents if parent.name == "issues"]
        if self._exports:
            roots.append(self._exports)
        if not any(_is_inside(path, root) for root in roots):
            raise RunError(404, "FILE_MISSING", "This file is gone.")
        return path, row["name"] or path.name

    def review(
        self, wanted: Filter, ids: Optional[Sequence[str]], reviewed: bool
    ) -> List[str]:
        """Mark issues as reviewed, or undo that. Nothing is deleted.

        Args:
            wanted: Which issues.
            ids: Only these.
            reviewed: Whether they are reviewed now.

        Returns:
            IDs of the issues that changed, to undo it
        """
        where, values = wanted._replace(reviewed=not reviewed).to_sql()
        if ids is not None:
            where += " AND key IN (SELECT value FROM json_each(?))"
            values.append(json.dumps(ids))
        with self._transaction():
            found = [
                row["key"]
                for row in self._db.execute(
                    f"SELECT key FROM issues WHERE {where}", values
                )
            ]
            if reviewed:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self._db.executemany(
                    "INSERT INTO issues_reviewed VALUES (?, ?)",
                    [(key, now) for key in found],
                )
            else:
                self._db.executemany(
                    "DELETE FROM issues_reviewed WHERE key = ?",
                    [(key,) for key in found],
                )
        return found


class _Transaction:
    """All or nothing, and no other thread in between."""

    def __init__(self, lock: Any, db: sqlite3.Connection):
        self._lock = lock
        self._db = db

    def __enter__(self) -> None:
        self._lock.acquire()
        try:
            self._db.execute("BEGIN IMMEDIATE")
        except BaseException:
            self._lock.release()
            raise

    def __exit__(self, kind: Any, *_: Any) -> None:
        try:
            self._db.execute("ROLLBACK" if kind else "COMMIT")
        finally:
            self._lock.release()


def _is_inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):  # Such as a link to itself
        return False


def _find_media_type(path: Path) -> Optional[str]:
    """Return image, video or audio, also for files without a known extension."""
    guessed = mimetypes.guess_type(path.name)[0]
    if not guessed or guessed == "application/octet-stream":
        try:
            guessed = magic.from_file(str(path), mime=True)
        except Exception:  # pylint: disable=broad-exception-caught
            return None
    kind = guessed.split("/")[0]
    return kind if kind in ("image", "video", "audio") else None


def _clean(text: Optional[str]) -> Optional[str]:
    """Names that aren't Unicode can't be stored or sent as they are."""
    return text.encode("utf-8", "replace").decode() if text else None


def _find_folder(
    entry: Dict[str, Any], export: Optional[str], kind: str
) -> Optional[str]:
    """Return the folder of a file in its export, if it is known."""
    value = entry.get("file_path")
    if kind == "missing_media" or not isinstance(value, str):
        return None
    parts = Path(value).parts[:-1]
    for index in range(len(parts) - 1, -1, -1):
        if parts[index] == export:
            return "/".join(parts[index + 1 :]) or None
    return None
