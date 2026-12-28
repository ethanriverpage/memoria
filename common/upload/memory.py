"""Remember which media is in Immich.

A small database that holds hashes, Immich asset IDs and times. It never holds file
names, contacts, message text or the key.
"""

import logging
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Callable,
    Dict,
    Iterable,
    Iterator,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)
from urllib.parse import urlsplit

from common.upload.caption_store import CaptionStore, OtherAccount

logger = logging.getLogger(__name__)

DATABASE_VARIABLE = "UPLOAD_DATABASE_PATH"

_SCHEMA = """
-- One row for each file that Immich confirmed. Different files can have the same
-- media, so a media hash can have several rows.
CREATE TABLE IF NOT EXISTS uploads (
    server TEXT NOT NULL,
    account TEXT NOT NULL,
    media_hash TEXT NOT NULL,
    sha1 TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    uploaded_at TEXT,
    remembered_at TEXT NOT NULL,
    PRIMARY KEY (account, media_hash, server, sha1)
) WITHOUT ROWID;
-- Files that are being uploaded. What is still here afterwards was interrupted, and
-- only Immich knows whether it arrived.
CREATE TABLE IF NOT EXISTS attempts (
    server TEXT NOT NULL,
    account TEXT NOT NULL,
    media_hash TEXT NOT NULL,
    sha1 TEXT NOT NULL,
    PRIMARY KEY (account, media_hash, server, sha1)
) WITHOUT ROWID;
-- What the photos show. Different media can be the same picture. Files with the same
-- media hash always have the same picture hash, so this is the same for all accounts.
CREATE TABLE IF NOT EXISTS pictures (
    media_hash TEXT NOT NULL PRIMARY KEY,
    picture_hash TEXT NOT NULL
) WITHOUT ROWID;
-- Where memoria captions keeps the original captions, if it changed any
CREATE TABLE IF NOT EXISTS caption_files (
    account TEXT NOT NULL PRIMARY KEY,
    path TEXT NOT NULL
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS pictures_by_picture ON pictures (picture_hash);
"""

# SQLite allows 999 variables in older versions
_CHUNK = 500


class Remembered(NamedTuple):
    """A file with a certain media hash that Immich has, or may have.

    Attributes:
        sha1: Checksum of the uploaded file, in base64 like in Immich.
        asset_id: None if the upload was never confirmed.
        media_hash: Media hash of the uploaded file.
    """

    sha1: str
    asset_id: Optional[str]
    media_hash: str


class Confirmed(NamedTuple):
    """A file that Immich said it has. sha1 is in base64."""

    media_hash: str
    sha1: str
    asset_id: str


def database_path() -> Path:
    """Return where the database is.

    It doesn't depend on the current folder, as forgetting means uploading twice.
    """
    chosen = os.environ.get(DATABASE_VARIABLE)
    if chosen:
        return Path(chosen).expanduser().absolute()
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(base).expanduser() / "memoria/uploads.db"


def server_name(url: str) -> str:
    """Return the address of a server without a login, so that it can be stored."""
    parts = urlsplit(url if "://" in url else f"http://{url}")
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = f":{parts.port}" if parts.port else ""
    path = parts.path.rstrip("/").removesuffix("/api")
    return f"{parts.scheme.lower()}://{host}{port}{path}"


class UploadMemory:
    """The database for one account on one Immich server."""

    def __init__(self, path: Path, server: str, account: str):
        """Open or create the database.

        Args:
            path: Database file.
            server: Address of the server, from server_name().
            account: ID of the user in Immich.

        Raises:
            OSError: If the file can't be created.
            sqlite3.Error: If it can't be used.
        """
        self._path = path
        self._server = server
        self._account = account
        if not path.parent.exists():
            path.parent.mkdir(parents=True, mode=0o700)
        # SQLite gives its other files the same permissions
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        os.chmod(path, 0o600)
        self._db = sqlite3.connect(path, timeout=60, check_same_thread=False)
        try:
            self._db.executescript(_SCHEMA)
        except sqlite3.Error:
            self._db.close()
            raise

    @classmethod
    def open_read_only(cls, path: Path, server: str, account: str) -> "UploadMemory":
        """Open an existing database for find(). Nothing can be written to it.

        Raises:
            sqlite3.Error: If it can't be read.
        """
        memory = cls.__new__(cls)
        memory._path, memory._server, memory._account = path, server, account
        memory._db = sqlite3.connect(
            f"{path.absolute().as_uri()}?mode=ro",
            uri=True,
            timeout=60,
            check_same_thread=False,
        )
        return memory

    def close(self) -> None:
        """Close the database."""
        self._db.close()

    def find(
        self,
        media_hashes: Iterable[str],
        pictures: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, List[Remembered]]:
        """Look up media, also under other addresses of the same server.

        User IDs are unique across servers, so entries of another address are usually
        about the same server. Ask Immich before relying on any of them.

        Args:
            media_hashes: What to look up.
            pictures: Picture hashes by media hash. Files with the same picture are
                found as well.

        Returns:
            What is known for each hash, the same media first. Hashes without an entry
            are missing.
        """
        wanted = sorted(set(media_hashes))
        pictures = pictures or {}
        same_picture: Dict[str, List[str]] = {}
        shown = {pictures[h] for h in wanted if h in pictures}
        for media_hash, picture in self._select_pictures("picture_hash", shown):
            same_picture.setdefault(picture, []).append(media_hash)
        others = {
            h: [o for o in same_picture.get(pictures.get(h, ""), []) if o != h]
            for h in wanted
        }
        rows = self._find_exactly({*wanted, *(o for some in others.values() for o in some)})
        found: Dict[str, List[Remembered]] = {}
        for media_hash in wanted:
            entries = [e for h in (media_hash, *others[media_hash]) for e in rows.get(h, [])]
            if entries:
                found[media_hash] = entries
        return found

    def _find_exactly(self, media_hashes: Iterable[str]) -> Dict[str, List[Remembered]]:
        wanted = sorted(media_hashes)
        found: Dict[str, List[Remembered]] = {}
        for start in range(0, len(wanted), _CHUNK):
            chunk = wanted[start : start + _CHUNK]
            marks = ",".join("?" * len(chunk))
            rows = self._db.execute(
                "SELECT media_hash, sha1, asset_id, server FROM uploads"
                f" WHERE account = ? AND media_hash IN ({marks})"
                " UNION ALL SELECT media_hash, sha1, NULL, server FROM attempts"
                f" WHERE account = ? AND media_hash IN ({marks})",
                (self._account, *chunk, self._account, *chunk),
            ).fetchall()
            # This server first
            for media_hash, sha1, asset_id, _ in sorted(
                rows, key=lambda row: (row[3] != self._server, row[2] is None, row[1])
            ):
                entry = Remembered(sha1, asset_id, media_hash)
                found.setdefault(media_hash, []).append(entry)
        return found

    def find_pictures(self, media_hashes: Iterable[str]) -> Dict[str, str]:
        """Return the known picture hashes by media hash."""
        return dict(self._select_pictures("media_hash", media_hashes))

    def _select_pictures(
        self, column: str, values: Iterable[str]
    ) -> Iterator[Tuple[str, str]]:
        """List (media hash, picture hash) where a column has one of the values."""
        # A database of an earlier version can be open for reading only
        if not self._db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pictures'"
        ).fetchone():
            return
        wanted = sorted(set(values))
        for start in range(0, len(wanted), _CHUNK):
            chunk = wanted[start : start + _CHUNK]
            marks = ",".join("?" * len(chunk))
            yield from self._db.execute(
                "SELECT media_hash, picture_hash FROM pictures"
                f" WHERE {column} IN ({marks}) ORDER BY media_hash",
                chunk,
            ).fetchall()

    def remember_pictures(self, pictures: Mapping[str, str]) -> None:
        """Store picture hashes by media hash."""
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO pictures VALUES (?, ?)", list(pictures.items())
            )

    def set_caption_file(self, path: Path) -> None:
        """Remember where the original captions of this account are."""
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO caption_files VALUES (?, ?)",
                (self._account, str(path.absolute())),
            )

    def open_captions(self) -> Optional[CaptionStore]:
        """Open the original captions, or return None if there are none.

        Raises:
            sqlite3.Error: If they can't be read.
        """
        row = self._db.execute(
            "SELECT path FROM caption_files WHERE account = ?", (self._account,)
        ).fetchone()
        if not row or not Path(row[0]).is_file():
            return None
        try:
            return CaptionStore(Path(row[0]), self._account)
        except OtherAccount:
            return None

    def start_uploading(self, files: Iterable[Tuple[str, str]]) -> None:
        """Note (media hash, SHA-1) of files before they are uploaded."""
        with self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO attempts VALUES (?, ?, ?, ?)",
                [(self._server, self._account, *file) for file in files],
            )

    def remember(self, files: Sequence[Confirmed], uploaded_now: bool) -> int:
        """Store files that Immich confirmed.

        Args:
            files: The files.
            uploaded_now: Whether they were just uploaded. Otherwise the time isn't
                known.

        Returns:
            Number of files that were not remembered yet.
        """
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        new = 0
        with self._db:
            for media_hash, sha1, asset_id in files:
                key = (self._server, self._account, media_hash, sha1)
                new += self._db.execute(
                    "INSERT OR IGNORE INTO uploads VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (*key, asset_id, now if uploaded_now else None, now),
                ).rowcount
                self._db.execute(
                    "UPDATE uploads SET asset_id = ?,"
                    " uploaded_at = COALESCE(?, uploaded_at) WHERE server = ?"
                    " AND account = ? AND media_hash = ? AND sha1 = ? AND asset_id != ?",
                    (asset_id, now if uploaded_now else None, *key, asset_id),
                )
                self._db.execute(
                    "DELETE FROM attempts WHERE server = ? AND account = ?"
                    " AND media_hash = ? AND sha1 = ?",
                    key,
                )
        return new

    @contextmanager
    def exclusive(self, on_wait: Optional[Callable[[], None]] = None) -> Iterator[None]:
        """Let only one upload on this computer run at a time.

        Otherwise two runs could both find that a photo is missing, and upload it.
        The lock is a transaction, so it ends with the process, however that ends.

        Args:
            on_wait: Called once if another run has to finish first.
        """
        lock = sqlite3.connect(
            f"{self._path}.lock", timeout=0, isolation_level=None, check_same_thread=False
        )
        try:
            os.chmod(f"{self._path}.lock", 0o600)
            waiting = False
            while True:
                try:
                    lock.execute("BEGIN EXCLUSIVE")
                    break
                except sqlite3.OperationalError as e:
                    if "locked" not in str(e):
                        raise
                    if not waiting:
                        logger.info("Waiting for the upload of another run")
                        if on_wait:
                            on_wait()
                        waiting = True
                    time.sleep(0.5)
            yield
        finally:
            lock.close()
