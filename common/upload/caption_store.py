"""Remember captions from before contact names were written into them.

memoria captions changes captions in Immich, and keeps the original ones here. Uploads
and the cleanup of copies need them too: files still have the original captions, so
without this their lines would look new.
"""

import sqlite3
import threading
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from common.upload.details import (
    can_merge,
    correct_senders,
    merge_descriptions,
    missing_lines,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS captions (
    asset_id TEXT PRIMARY KEY,
    original TEXT NOT NULL,
    written TEXT NOT NULL,   -- What Immich should have now
    previous TEXT NOT NULL   -- What it has if writing was interrupted
);
CREATE TABLE IF NOT EXISTS links (
    asset_id TEXT NOT NULL,
    source TEXT NOT NULL,    -- Platform and service in the caption
    text TEXT NOT NULL,      -- The person in the original caption
    platform TEXT NOT NULL,
    identity_type TEXT NOT NULL,
    identity_value TEXT NOT NULL,
    PRIMARY KEY (asset_id, source, text)
);
CREATE TABLE IF NOT EXISTS account (user_id TEXT NOT NULL);
"""


class Identity(NamedTuple):
    """An account, number or address. Never changes, whatever contact it belongs to.

    The viewer also has a UUID for each, but makes new ones after its data is deleted.
    """

    platform: str
    type: str
    value: str


Links = Dict[Tuple[str, str], Identity]


class OtherAccount(Exception):
    """The captions here belong to another Immich account."""


class Saved(NamedTuple):
    """A caption that was changed before."""

    original: str
    written: str
    previous: str

    def original_of(self, current: str) -> str:
        """Return the original caption, with what was added in Immich since."""
        if current in (self.written, self.previous, self.original):
            return self.original
        return merge_descriptions(self.original, [missing_lines(self.written, current)])

    def is_edited(self, current: str) -> bool:
        """Whether someone changed the caption, other than by adding to it."""
        if current in (self.written, self.previous, self.original):
            return False
        if not can_merge(current):
            return True
        merged = merge_descriptions(self.written, [current])
        return merged != correct_senders(current)


class CaptionStore:
    """captions.db in the data folder. Deleting the viewer's messages keeps it.

    Can be used by several threads.
    """

    def __init__(self, path: Path, user_id: str):
        """Open the file. Create it with make_private_file() first.

        Raises:
            OtherAccount: If it was used with another Immich account
        """
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, timeout=60, check_same_thread=False)
        try:
            self._db.executescript(_SCHEMA)
        except sqlite3.Error:
            self._db.close()
            raise
        row = self._db.execute("SELECT user_id FROM account").fetchone()
        if row is None:
            with self._db:
                self._db.execute("INSERT INTO account VALUES (?)", (user_id,))
        elif row[0] != user_id:
            self._db.close()
            raise OtherAccount

    def close(self) -> None:
        self._db.close()

    def get(self, asset_id: str) -> Optional[Saved]:
        with self._lock:
            row = self._db.execute(
                "SELECT original, written, previous FROM captions WHERE asset_id = ?",
                (asset_id,),
            ).fetchone()
        return Saved(*row) if row else None

    def all(self) -> List[Tuple[str, Saved]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT asset_id, original, written, previous FROM captions"
            ).fetchall()
        return [(id, Saved(*rest)) for id, *rest in rows]

    def put(self, asset_id: str, saved: Saved) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO captions VALUES (?, ?, ?, ?)", (asset_id, *saved)
            )

    def links(self, asset_id: str) -> Links:
        with self._lock:
            rows = self._db.execute(
                """SELECT source, text, platform, identity_type, identity_value
                   FROM links WHERE asset_id = ?""",
                (asset_id,),
            ).fetchall()
        return {(source, text): Identity(*rest) for source, text, *rest in rows}

    def add_links(self, asset_id: str, links: Links) -> None:
        with self._lock, self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO links VALUES (?, ?, ?, ?, ?, ?)",
                [(asset_id, *key, *identity) for key, identity in links.items()],
            )

    def forget(self, asset_id: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM captions WHERE asset_id = ?", (asset_id,))
            self._db.execute("DELETE FROM links WHERE asset_id = ?", (asset_id,))
