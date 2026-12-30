"""What is in each export, kept so that only new and changed ones are looked into."""

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

from common.runs.registry import REPO_ROOT

logger = logging.getLogger(__name__)

# How long an export isn't even compared with what is known of it
_COMPARE_SECONDS = 300
# An export can still be copied while it is looked into, deep in its folders where
# nobody would notice. So what is found in a new one only counts for a short time
_SETTLED_SECONDS = 24 * 3600
# Files in the folder of an export are compared too, unless there are very many
_COMPARED_FILES = 200
# Results of another version of this code may be wrong
_CODE = ("common", "processors", "viewer/processors", "viewer/runs")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS export_details (
    part TEXT NOT NULL,        -- What was looked for
    path TEXT NOT NULL,        -- Folder of the export
    version TEXT NOT NULL,     -- Of the code that looked
    state TEXT NOT NULL,       -- To see whether the export changed
    is_settled INTEGER NOT NULL,
    details TEXT NOT NULL,
    PRIMARY KEY (part, path)
);
"""

Key = Tuple[str, Path]  # Part and folder of the export


class _State(NamedTuple):
    """What an export looks like from outside."""

    text: str
    newest: float  # When something in it changed last, as far as that can be seen


class _Known(NamedTuple):
    version: str
    state: str
    is_settled: bool
    details: Any
    compared: Optional[float] = None  # None if that was before the site started
    modified: Optional[int] = None  # Time of the folder then


def _read_state(path: Path) -> _State:
    """Describe an export without going through all of it.

    Raises:
        OSError: If it can't be read
    """
    own = path.stat()
    newest = max(own.st_mtime, own.st_ctime)
    with os.scandir(path) as found:
        entries = sorted(found, key=lambda entry: entry.name)
    parts: List[Any] = [own.st_mtime_ns, len(entries)]
    for entry in entries:
        if entry.is_dir() or len(entries) <= _COMPARED_FILES:
            try:
                info = entry.stat()
            except OSError:  # Such as a link to a file that is gone
                continue
            parts.append((entry.name, info.st_mtime_ns, info.st_size))
            newest = max(newest, info.st_mtime, info.st_ctime)
    text = json.dumps(parts).encode("utf-8", "surrogatepass")
    return _State(hashlib.sha256(text).hexdigest(), newest)


def _read_version() -> str:
    """Return something that changes with the code that looks into exports."""
    digest = hashlib.sha256()
    for folder in _CODE:
        for path in sorted((REPO_ROOT / folder).rglob("*.py")):
            digest.update(path.read_bytes())
    return digest.hexdigest()


class ExportDetails:
    """Looks into exports in the background, one at a time, and remembers the result."""

    def __init__(self, database: Path, parts: Dict[str, Callable[[Path], Any]]):
        """Load what is known.

        Args:
            database: File that can be shared with other tables.
            parts: What to look for, with functions that do it for the folder of an
                export. They return something for JSON, which is empty if there is
                nothing.
        """
        self._parts = parts
        self._version = _read_version()
        self._changed = threading.Condition()
        self._waiting: Dict[Key, bool] = {}  # Whether to look in any case. In order
        self._current: Optional[Key] = None
        self._thread: Optional[threading.Thread] = None
        self._stopping = False
        self._db = sqlite3.connect(
            database, check_same_thread=False, isolation_level=None, timeout=30
        )
        self._db.executescript(_SCHEMA)
        self._known: Dict[Key, _Known] = {
            (part, Path(path)): _Known(
                version, state, bool(settled), json.loads(details)
            )
            for part, path, version, state, settled, details in self._db.execute(
                "SELECT part, path, version, state, is_settled, details"
                " FROM export_details"
            )
        }

    def stop(self) -> None:
        """Stop without waiting for the current export, which can take minutes."""
        with self._changed:
            self._stopping = True
            self._waiting.clear()
            self._db.close()
            self._changed.notify_all()

    def get(
        self, keys: Iterable[Key], refresh: bool = False, wait: bool = True
    ) -> Tuple[Dict[Key, Any], bool]:
        """Return what is in exports. Looks into those that are new or have changed.

        Args:
            keys: What to return.
            refresh: Look into all of them again.
            wait: Return when all of it is up to date, instead of what is known now.

        Returns:
            Tuple of (what is known by key, whether some of it may still change)
        """
        keys = list(keys)
        # Before the lock, as this can be slow on a network drive
        outdated = [key for key in keys if refresh or not self._is_recent(key)]
        with self._changed:
            if wait:  # Somebody waits for these, so they go first
                others = {k: v for k, v in self._waiting.items() if k not in outdated}
                first = {k: self._waiting.get(k, False) for k in outdated}
                self._waiting = {**first, **others}
            for key in outdated:
                if refresh or key != self._current:
                    self._waiting[key] = refresh or self._waiting.get(key, False)
                else:
                    self._waiting.pop(key, None)
            if self._waiting and self._thread is None and not self._stopping:
                self._thread = threading.Thread(
                    target=self._work, name="exports", daemon=True
                )
                self._thread.start()
            if wait:
                wanted = set(keys)
                self._changed.wait_for(
                    lambda: self._stopping
                    or not (wanted & self._waiting.keys() or self._current in wanted)
                )
            found = {k: self._known[k].details for k in keys if k in self._known}
            return found, bool(self._waiting or self._current)

    def _is_recent(self, key: Key) -> bool:
        with self._changed:
            known = self._known.get(key)
        if known is None or known.compared is None:
            return False
        if time.monotonic() - known.compared >= _COMPARE_SECONDS:
            return False
        try:
            return known.modified in (None, key[1].stat().st_mtime_ns)
        except OSError:  # Looking again would not help
            return True

    def _work(self) -> None:
        while True:
            with self._changed:
                self._current = None
                self._changed.notify_all()
                if self._stopping or not self._waiting:
                    self._thread = None
                    return
                self._current = key = next(iter(self._waiting))
                force = self._waiting.pop(key)
                known = self._known.get(key)
            try:
                found = self._look(key, known, force)
            except Exception:
                logger.exception("Can't look into an export")
                found = self._give_up(known)
            with self._changed:
                if not self._stopping:
                    self._remember(key, found)

    def _look(self, key: Key, known: Optional[_Known], force: bool) -> _Known:
        part, path = key
        modified = path.stat().st_mtime_ns
        state = _read_state(path)
        compared = time.monotonic()
        if (
            known
            and not force
            and known.is_settled
            and (known.version, known.state) == (self._version, state.text)
        ):
            return known._replace(compared=compared, modified=modified)
        started = time.time()
        details = self._parts[part](path)
        # Nothing is also what is found if a drive is disconnected meanwhile
        is_settled = (
            bool(details)
            and started - state.newest > _SETTLED_SECONDS
            and _read_state(path).text == state.text
        )
        return _Known(
            self._version, state.text, is_settled, details, time.monotonic(), modified
        )

    def _give_up(self, known: Optional[_Known]) -> _Known:
        """Keep what is known of an export that can't be read, and try again later."""
        known = known or _Known("", "", False, None)
        return known._replace(is_settled=False, compared=time.monotonic())

    def _remember(self, key: Key, found: _Known) -> None:
        before = self._known.get(key)
        self._known[key] = found
        if before and before[:4] == found[:4]:
            return
        if not found.version:
            return  # It couldn't be read
        try:
            self._db.execute(
                "INSERT OR REPLACE INTO export_details"
                " (part, path, version, state, is_settled, details)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (key[0], str(key[1]), *found[:3], json.dumps(found.details)),
            )
        except sqlite3.Error:  # It is only looked into again after a restart
            logger.exception("Can't save what is in an export")
