"""The exports whose messages, photos and videos the site can show."""

import logging
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

import viewer.processors  # noqa: F401  # Registers them
from viewer.db import get_connection
from viewer.pipeline.coordinator import CONTACTS_FILE
from viewer.processors.registry import get_registry

logger = logging.getLogger(__name__)

CONTACTS = "contacts"  # Instead of a platform


class MessageExport(NamedTuple):
    """An export for the site, or the file with contacts next to the exports."""

    name: str  # Of its folder, unless several have the same one
    path: Path
    platforms: Tuple[str, ...]  # A folder can have several, such as one from Google
    estimated: Optional[int]  # Messages, photos and videos, as far as that is known
    nested_in: Optional[str]  # Folder that exports are sorted into, such as "imessage"


class MessageFolder:
    """A folder with exports for the site."""

    def __init__(self, root: Path):
        self.root = root

    def folders(self) -> List[Path]:
        """List what can be an export, or a folder that exports are sorted into."""
        return get_registry().list_folders(self.root)

    @staticmethod
    def describe(folder: Path) -> List[Dict[str, Any]]:
        """List what a folder has for the site. Counting it takes a while."""
        return [
            {
                "path": str(info.path),
                # The same export can be there twice, once as a link
                "real_path": str(info.path.resolve()),
                "platform": info.platform.value,
                "estimated": info.estimated_messages,
            }
            for info in get_registry().scan_folder(folder)
        ]

    def exports(
        self, described: Iterable[List[Dict[str, Any]]]
    ) -> Dict[str, MessageExport]:
        """Return the exports by name.

        Args:
            described: From describe(), in the order of the folders.
        """
        unique: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for item in (item for items in described for item in items):
            unique.setdefault((item["real_path"], item["platform"]), item)
        found: Dict[Path, List[Dict[str, Any]]] = {}
        for item in unique.values():
            found.setdefault(Path(item["path"]), []).append(item)
        times = Counter(path.name for path in found)
        exports = {}
        contacts = self.root / CONTACTS_FILE
        if contacts.is_file():
            exports[CONTACTS_FILE] = MessageExport(
                CONTACTS_FILE, contacts, (CONTACTS,), None, None
            )
        for path, items in found.items():
            relative = path.relative_to(self.root)
            name = path.name
            if times[name] > 1:
                name = relative.as_posix()
            exports[name] = MessageExport(
                name,
                path,
                tuple(sorted(item["platform"] for item in items)),
                sum(item["estimated"] for item in items),
                relative.parts[0] if len(relative.parts) > 1 else None,
            )
        return exports


class Added(NamedTuple):
    """What the site has of an export."""

    count: int  # Messages, photos and videos. All contacts for a file with contacts
    is_complete: bool  # Whether everything in it that the site can show was imported


def count_added(exports: Dict[str, MessageExport]) -> Dict[str, Added]:
    """Return how much of each export the site has. Others are left out."""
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
    added = {}
    for name, export in exports.items():
        if export.platforms == (CONTACTS,):
            if contacts:
                added[name] = Added(contacts, True)
            continue
        counts = []
        for platform in export.platforms:
            # Older imports could only read a Takeout folder itself
            for path in (export.path, export.path / "Takeout"):
                count = known.get((str(path), platform))
                if count is not None:
                    counts.append(count)
                    break
        if counts:
            added[name] = Added(sum(counts), len(counts) == len(export.platforms))
    return added
