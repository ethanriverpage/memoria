"""The exports whose messages the site can read."""

import logging
import os
import sqlite3
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import viewer.processors  # noqa: F401  # Registers them
from viewer.db import get_connection
from viewer.pipeline.coordinator import CONTACTS_FILE
from viewer.processors.registry import get_registry
from viewer.runs.exports import ExportError

logger = logging.getLogger(__name__)

CONTACTS = "contacts"  # Instead of a platform
_SCAN_SECONDS = 300


class MessageExport(NamedTuple):
    """An export with messages, or the file with contacts next to the exports."""

    name: str  # Of its folder, unless several have the same one
    path: Path
    platform: str
    estimated: Optional[int]  # Messages, as far as that is known
    nested_in: Optional[str]  # Folder that exports are sorted into, such as "imessage"


class MessageFolder:
    """A folder with exports for the site, which are addressed by name only."""

    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.Lock()
        self._scanned: Optional[Tuple[float, Any, Dict[str, MessageExport]]] = None

    def exports(self, refresh: bool = False) -> Dict[str, MessageExport]:
        """Return the exports by name. Looking into large ones takes a moment.

        Args:
            refresh: Look again, also if no folder was added or removed.
        """
        with self._lock:
            folders = self._list_folders()
            now = time.monotonic()
            if self._scanned and not refresh:
                scanned, known, exports = self._scanned
                if known == folders and now - scanned < _SCAN_SECONDS:
                    return exports
            exports = self._scan()
            self._scanned = (now, folders, exports)
            return exports

    def resolve(self, name: str) -> MessageExport:
        """Return an export.

        Raises:
            ExportError: If there is none with this name that has messages
        """
        export = self.exports().get(name)
        if export is None or not export.path.exists():
            raise ExportError(
                "NO_MESSAGES", "There are no messages in this export that can be added."
            )
        return export

    def _scan(self) -> Dict[str, MessageExport]:
        found = get_registry().scan_import_directory(self.root)
        times = Counter(export.path.name for export in found)
        exports = {}
        contacts = self.root / CONTACTS_FILE
        if contacts.is_file():
            exports[CONTACTS_FILE] = MessageExport(
                CONTACTS_FILE, contacts, CONTACTS, None, None
            )
        for export in found:
            relative = export.path.relative_to(self.root)
            name = export.path.name
            if times[name] > 1:
                name = relative.as_posix()
            exports[name] = MessageExport(
                name,
                export.path,
                export.platform.value,
                export.estimated_messages,
                relative.parts[0] if len(relative.parts) > 1 else None,
            )
        return exports

    def _list_folders(self) -> List[Tuple[str, int]]:
        """List what is there, to notice when that changes."""
        found = []
        for depth in ("*", "*/*"):
            for path in self.root.glob(depth):
                try:
                    if path.is_dir() or path.name == CONTACTS_FILE:
                        found.append((str(path), os.stat(path).st_mtime_ns))
                except OSError:
                    continue
        return sorted(found)


def count_added(exports: Dict[str, MessageExport]) -> Dict[str, int]:
    """Return how many messages of each export the site has. Others are left out."""
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT full_path, platform, message_count FROM exports"
            ).fetchall()
            contacts = conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0]
    except sqlite3.Error:
        logger.exception("Can't look up which exports were imported")
        return {}
    known = {(row["full_path"], row["platform"]): row["message_count"] for row in rows}
    counts = {}
    for name, export in exports.items():
        if export.platform == CONTACTS:
            if contacts:
                counts[name] = contacts
            continue
        # Older imports could only read a Takeout folder itself
        for path in (export.path, export.path / "Takeout"):
            count = known.get((str(path), export.platform))
            if count is not None:
                counts[name] = count
                break
    return counts
