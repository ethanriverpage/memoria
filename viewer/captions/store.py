"""Remember the captions from before, and who was meant in them."""

import sqlite3
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from viewer.captions.people import Identity
from viewer.private import make_private_file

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

Links = Dict[Tuple[str, str], Identity]


class OtherAccount(Exception):
    """The captions here belong to another Immich account."""


class Saved(NamedTuple):
    """A caption that was changed before."""

    original: str
    written: str
    previous: str


class CaptionStore:
    """captions.db in the data folder. Deleting the viewer's messages keeps it."""

    def __init__(self, path: Path, user_id: str):
        """Open the file, or create it.

        Raises:
            OtherAccount: If it was used with another Immich account
        """
        make_private_file(path)
        self._db = sqlite3.connect(path)
        self._db.executescript(_SCHEMA)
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
        row = self._db.execute(
            "SELECT original, written, previous FROM captions WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        return Saved(*row) if row else None

    def all(self) -> List[Tuple[str, Saved]]:
        rows = self._db.execute(
            "SELECT asset_id, original, written, previous FROM captions"
        ).fetchall()
        return [(id, Saved(*rest)) for id, *rest in rows]

    def put(self, asset_id: str, saved: Saved) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO captions VALUES (?, ?, ?, ?)", (asset_id, *saved)
            )

    def links(self, asset_id: str) -> Links:
        rows = self._db.execute(
            """SELECT source, text, platform, identity_type, identity_value
               FROM links WHERE asset_id = ?""",
            (asset_id,),
        )
        return {(source, text): Identity(*rest) for source, text, *rest in rows}

    def add_links(self, asset_id: str, links: Links) -> None:
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO links VALUES (?, ?, ?, ?, ?, ?)",
                [(asset_id, *key, *identity) for key, identity in links.items()],
            )

    def forget(self, asset_id: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM captions WHERE asset_id = ?", (asset_id,))
            self._db.execute("DELETE FROM links WHERE asset_id = ?", (asset_id,))
