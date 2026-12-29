"""Add photos and videos that don't belong to a message."""

import json
import logging
import mimetypes
import sqlite3
from pathlib import Path
from typing import Iterable, NamedTuple, Optional
from uuid import uuid4

from common.files.types import MediaType, get_media_type
from viewer.db import get_connection, get_transaction
from viewer.processors.types import MISSING_TIMESTAMP, NormalizedMediaItem
from .media_processor import MediaProcessor

logger = logging.getLogger(__name__)


class Counts(NamedTuple):
    """What became of some photos and videos."""

    added: int = 0
    skipped: int = 0  # They were there already
    failed: int = 0


class _File(NamedTuple):
    path: str
    size: int
    checksum: str


class MediaWriter:
    """Adds photos and videos, each file once per platform."""

    BATCH_SIZE = 100  # Files per transaction, as all of them have to be read

    def __init__(self, processor: MediaProcessor):
        self._processor = processor

    def write(self, items: Iterable[NormalizedMediaItem], export_id: str) -> Counts:
        """Add some photos and videos. Albums of known files are added to them."""
        added = skipped = failed = 0
        found = []
        for item in items:
            # Reading them takes time, so nothing is locked meanwhile
            try:
                found.append((item, self._read(item)))
            except OSError as e:
                logger.warning(f"Can't read a file of {item.platform.value}: {e}")
                failed += 1
        with get_transaction() as conn:
            for item, file in found:
                if self._add(conn, item, file, export_id):
                    added += 1
                else:
                    skipped += 1
        return Counts(added, skipped, failed)

    def _read(self, item: NormalizedMediaItem) -> _File:
        """Look at a file. One that was imported before isn't read again."""
        path = item.file.source_path.absolute()
        size = path.stat().st_size
        with get_connection() as conn:
            known = conn.execute(
                "SELECT checksum FROM media_items"
                " WHERE source_path = ? AND platform = ? AND size_bytes = ?",
                (str(path), item.platform.value, size),
            ).fetchone()
        checksum = known["checksum"] if known else self._processor.checksum(path)
        return _File(str(path), size, checksum)

    def _add(
        self,
        conn: sqlite3.Connection,
        item: NormalizedMediaItem,
        file: _File,
        export_id: str,
    ) -> bool:
        """Add a file, or what is new about it. Returns whether the file is new."""
        known = conn.execute(
            "SELECT id, timestamp, caption, albums, source_path FROM media_items"
            " WHERE platform = ? AND checksum = ?",
            (item.platform.value, file.checksum),
        ).fetchone()
        timestamp = item.timestamp.isoformat()
        if known is None:
            conn.execute(
                "INSERT INTO media_items (id, platform, export_id, timestamp, caption,"
                " albums, source_path, original_filename, mime_type, size_bytes, checksum)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid4()),
                    item.platform.value,
                    export_id,
                    timestamp,
                    item.caption,
                    json.dumps([item.album] if item.album else []),
                    file.path,
                    item.file.original_filename,
                    item.file.mime_type or _guess_type(Path(file.path)),
                    file.size,
                    file.checksum,
                ),
            )
            return True

        albums = json.loads(known["albums"])
        if item.album and item.album not in albums:
            albums.append(item.album)
        has_time = known["timestamp"] != MISSING_TIMESTAMP.isoformat()
        # Its export may be gone, while this one has it too
        is_there = Path(known["source_path"]).is_file()
        conn.execute(
            "UPDATE media_items SET timestamp = ?, caption = ?, albums = ?, source_path = ?"
            " WHERE id = ?",
            (
                known["timestamp"] if has_time else timestamp,
                known["caption"] or item.caption,
                json.dumps(albums),
                known["source_path"] if is_there else file.path,
                known["id"],
            ),
        )
        return False


def _guess_type(path: Path) -> Optional[str]:
    """Return the MIME type of a file. The gallery needs one to show it."""
    guessed = mimetypes.guess_type(path.name)[0]
    kind = get_media_type(path)
    # Not every system knows all of them, such as HEIC
    if kind in (MediaType.IMAGE, MediaType.VIDEO):
        if not (guessed or "").startswith(f"{kind.value}/"):
            return f"{kind.value}/{path.suffix.lower().lstrip('.')}"
    return guessed
