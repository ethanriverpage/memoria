"""Importing exports into a database, and reading back what matters in it."""

import sqlite3
from pathlib import Path
from typing import List, Optional

from viewer.db.connection import init_database
from viewer.pipeline.coordinator import ImportCoordinator


class Archive:
    """The database of a viewer, with an import folder next to it."""

    def __init__(self, folder: Path):
        self.root = folder / "import"
        self.path = folder / "messages.db"
        self.root.mkdir(parents=True)
        init_database(self.path)

    def run(self, *exports: Path, full_reimport: bool = False):
        """Import some exports in one go, and return the log."""
        return ImportCoordinator(self.root).run(
            export_paths=[str(export) for export in exports],
            full_reimport=full_reimport,
        )

    def query(self, sql: str, *values) -> List[sqlite3.Row]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, values).fetchall()
        finally:
            conn.close()

    def change(self, sql: str, *values) -> None:
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            conn.execute(sql, values)
        conn.close()

    def one(self, sql: str, *values):
        return self.query(sql, *values)[0][0]

    def messages(self, with_reactions: bool = False) -> List[tuple]:
        """Each message as (time, sender, text, files), oldest first."""
        rows = self.query(f"""
            SELECT SUBSTR(m.timestamp, 1, 16) AS at,
                   CASE WHEN m.is_from_me THEN 'Me' ELSE c.display_name END AS sender,
                   COALESCE(m.reaction_type, m.text) AS text,
                   (SELECT GROUP_CONCAT(name, ',') FROM (
                        SELECT original_filename AS name FROM attachments
                        WHERE message_id = m.id ORDER BY name)) AS files
            FROM messages m
            LEFT JOIN contact_identities i ON i.id = m.sender_identity_id
            LEFT JOIN contacts c ON c.id = i.contact_id
            WHERE m.message_type != 'reaction' OR {int(with_reactions)}
            ORDER BY 1, 2, 3, 4""")
        return [
            (r["at"].replace("T", " "), r["sender"], r["text"], r["files"])
            for r in rows
        ]

    def conversations(self) -> List[tuple]:
        """Each conversation as (platform ID, name shown, number of messages)."""
        rows = self.query("""
            SELECT v.platform_id, COALESCE(v.name, c.display_name), v.message_count
            FROM conversations v LEFT JOIN contacts c ON c.id = v.contact_id
            ORDER BY 1""")
        return [tuple(row) for row in rows]

    def contact(self, name: str) -> Optional[str]:
        """ID of the contact a name on Instagram belongs to."""
        rows = self.query(
            "SELECT contact_id FROM contact_identities WHERE identity_value = ?",
            name.lower(),
        )
        return rows[0][0] if rows else None

    def check(self) -> None:
        """Fail if the rows of the database don't fit together."""
        assert self.query("PRAGMA foreign_key_check") == []
        assert self.one("PRAGMA integrity_check") == "ok"
        self.change(
            "INSERT INTO messages_fts(messages_fts, rank) VALUES ('integrity-check', 1)"
        )
        assert self.query("""
            SELECT c.id FROM conversations c WHERE message_count != (
                SELECT COUNT(*) FROM messages WHERE conversation_id = c.id)""") == []
        assert self.query("""
            SELECT e.id FROM exports e WHERE message_count != (
                SELECT COUNT(*) FROM messages WHERE export_id = e.id)""") == []
        assert self.query("""
            SELECT c.id FROM contacts c WHERE message_count != (
                SELECT COUNT(*) FROM messages m JOIN contact_identities i
                ON i.id = m.sender_identity_id WHERE i.contact_id = c.id)""") == []
