"""Find the processed version of photos and videos that the site shows.

Processing records the hash of the original next to each file it writes, and an import
stores the same hash. So neither has to know about the other, and it doesn't matter
which one came first.
"""

import logging
import os
import queue
import sqlite3
import threading
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, NamedTuple, Optional, Set, Tuple

from common.files.written import RECORD_NAME, read_record
from viewer.db import get_connection, get_db_path, get_transaction
from viewer.db.enums import Platform

logger = logging.getLogger(__name__)

# A platform and the hash of an original
Key = Tuple[str, str]

_RETRY_SECONDS = 5.0
_ATTEMPTS = 60  # An import can keep the database busy for a while

# Folders in the output are named platform/username/kind
_PLATFORMS = {
    ("Discord", None): Platform.DISCORD,
    ("Google", "chat"): Platform.GOOGLE_CHAT,
    ("Google", "photos"): Platform.GOOGLE_PHOTOS,
    ("Google", "voice"): Platform.GOOGLE_VOICE,
    ("iMessage", None): Platform.IMESSAGE,
    ("Instagram", "messages"): Platform.INSTAGRAM,
    ("Instagram", "public-media"): Platform.INSTAGRAM_MEDIA,
    ("Snapchat", "memories"): Platform.SNAPCHAT_MEMORIES,
    ("Snapchat", "messages"): Platform.SNAPCHAT,
}


class ProcessedFile(NamedTuple):
    """A file that processing made.

    Attributes:
        path: Where it is.
        output: The output folder that it is in.
        platform: What it was made from, or None if that isn't known.
        checksum: Hash of the original.
        overlay: Hash of the overlay that is on it, or None.
    """

    path: str
    output: str
    platform: Optional[str]
    checksum: str
    overlay: Optional[str]


def read_output(output: Path) -> Iterator[ProcessedFile]:
    """List the files in an output folder whose original is known."""
    for folder, folders, names in os.walk(output):
        # Files in issues/ are incomplete, or no more than copies
        folders[:] = sorted(n for n in folders if n != "issues" and n[0] != ".")
        if RECORD_NAME not in names:
            continue
        there = set(names)
        platform = _platform_of(Path(folder))
        for name, source in sorted(read_record(Path(folder)).items()):
            checksum, _, overlay = source.partition("+")
            if checksum and name in there:
                path = os.path.join(folder, name)
                yield ProcessedFile(
                    path, str(output), platform, checksum, overlay or None
                )


def _platform_of(folder: Path) -> Optional[str]:
    parts = folder.parts
    for index in range(len(parts) - 1, -1, -1):
        kind = parts[index + 2] if index + 2 < len(parts) else None
        platform = _PLATFORMS.get((parts[index], None)) or _PLATFORMS.get(
            (parts[index], kind)
        )
        if platform:
            return platform.value
    return None


def link_output(output: Path) -> None:
    """Store which files are in an output folder, in place of what was known of it."""
    if not output.is_dir() and not output.parent.is_dir():
        return  # Probably on a drive that isn't connected
    files = {file.path: file for file in read_output(output)}
    with get_transaction() as conn:
        old = {
            row["path"]: ProcessedFile(*row)
            for row in conn.execute(
                "SELECT path, output, platform, checksum, overlay FROM processed_files"
                " WHERE output = ?",
                (str(output),),
            )
        }
        if old == files:
            return
        conn.execute("DELETE FROM processed_files WHERE output = ?", (str(output),))
        conn.executemany(
            "INSERT OR REPLACE INTO processed_files"
            " (path, output, platform, checksum, overlay) VALUES (?, ?, ?, ?, ?)",
            files.values(),
        )
        _forget_thumbnails(conn, _overlays(old.values()) ^ _overlays(files.values()))


def _overlays(files: Iterable[ProcessedFile]) -> Set[Tuple[str, str]]:
    return {(file.checksum, file.overlay) for file in files if file.overlay}


def _forget_thumbnails(
    conn: sqlite3.Connection, changed: Set[Tuple[str, str]]
) -> None:
    """Delete thumbnails that look different now. They are made again when needed."""
    if not changed:
        return
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS changed_overlays (checksum TEXT)")
    conn.execute("DELETE FROM changed_overlays")
    conn.executemany(
        "INSERT INTO changed_overlays VALUES (?)", {(key,) for key, _ in changed}
    )
    for table in ("attachments", "media_items"):
        conn.execute(
            f"UPDATE {table} SET thumbnail_data = NULL WHERE thumbnail_data IS NOT NULL"
            " AND checksum IN (SELECT checksum FROM changed_overlays)"
        )


def find_processed(
    conn: sqlite3.Connection, keys: Iterable[Key], must_exist: bool = False
) -> Dict[Key, ProcessedFile]:
    """Return the processed version of originals, for those that have one.

    Args:
        conn: Connection to the database.
        keys: Platform and checksum of each original.
        must_exist: Leave out files that are gone. Slow for many files.
    """
    keys = {(platform, checksum) for platform, checksum in keys if checksum}
    checksums = sorted({checksum for _, checksum in keys})
    found: Dict[str, List[ProcessedFile]] = defaultdict(list)
    for start in range(0, len(checksums), 500):  # SQLite limits the parameters
        some = checksums[start : start + 500]
        for row in conn.execute(
            "SELECT path, output, platform, checksum, overlay FROM processed_files"
            f" WHERE checksum IN ({','.join('?' * len(some))}) ORDER BY id DESC",
            some,
        ):
            file = ProcessedFile(*row)
            if not must_exist or Path(file.path).is_file():
                found[file.checksum].append(file)
    chosen = {key: _choose(found[key[1]], key[0]) for key in keys if key[1] in found}
    return {key: file for key, file in chosen.items() if file}


def _choose(files: List[ProcessedFile], platform: str) -> Optional[ProcessedFile]:
    """Pick one of the files that were made from the same original, newest first."""
    own = [file for file in files if file.platform == platform]
    overlays: Dict[str, Set[Optional[str]]] = defaultdict(set)
    for file in own:
        overlays[file.output].add(file.overlay)
    known = {file.overlay for file in own if file.overlay}
    # The same video can be sent with different overlays, or once without. Nothing says
    # which message had which one, and a wrong one is worse than none. An output that
    # only has it without may be from before somebody matched the overlay
    if len(known) == 1 and all(len(found) == 1 for found in overlays.values()):
        return next(file for file in own if file.overlay)
    # If a photo is on several platforms, only one of them may have been written
    plain = [file for file in (*own, *files) if not file.overlay]
    return plain[0] if plain else None


def media_url(id: str, processed: Optional[ProcessedFile]) -> str:
    """Return the URL of an attachment, or of a photo or video without a message.

    Browsers keep pictures, so it changes if they look different with an overlay.
    """
    url = f"/api/media/attachments/{id}"
    if processed and processed.overlay:
        return f"{url}?overlay={processed.overlay[:16]}"
    return url


def thumbnail_url(url: str) -> str:
    """Return the URL of the thumbnail for a URL from media_url()."""
    path, mark, query = url.partition("?")
    return f"{path}/thumbnail{mark}{query}"


class OutputLinker:
    """Links output folders in the background, one after the other."""

    def __init__(self) -> None:
        self._queue: "queue.Queue[Path]" = queue.Queue()
        self._stopping = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._work, name="processed-files", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop soon. What is left is done at the next start."""
        self._stopping.set()
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None

    def add(self, output: Path) -> None:
        """Link an output, after those that wait already."""
        self._queue.put(output)

    def _work(self) -> None:
        while not self._stopping.is_set():
            try:
                output = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._link(output)
            except Exception:
                logger.exception("Can't link the processed files of an output")

    def _link(self, output: Path) -> None:
        if not get_db_path().is_file():
            return  # There is nothing to show
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                return link_output(output)
            except (sqlite3.OperationalError, TimeoutError):
                if attempt == _ATTEMPTS:
                    raise
                if self._stopping.wait(_RETRY_SECONDS):
                    return
