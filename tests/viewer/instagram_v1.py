"""
The import as it was before Instagram conversations were matched.

Makes databases with the old message IDs, for tests of the repair.
"""

import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.viewer.instagram_archive import Archive
from viewer.db.enums import MessageType
from viewer.processors.types import FILE_MESSAGE_TYPES, NormalizedMessage


def old_message_id(self: NormalizedMessage) -> str:
    """The Instagram part of generate_canonical_id() in the first version."""
    if self.message_type == MessageType.REACTION:
        parent_ts = self.raw_metadata.get("parent_timestamp", "")
        content = f"{self.reaction_type or ''}:{parent_ts}"
        ts_str = self.timestamp.strftime("%Y%m%d%H%M")
    elif self.message_type in FILE_MESSAGE_TYPES and not self.text:
        ts_str = self.timestamp.strftime("%Y%m%d%H%M%S")
        content = ":".join(sorted(a.original_filename or "" for a in self.attachments))
    else:
        ts_str = self.timestamp.strftime("%Y%m%d%H%M")
        content = self.text or ""
    content_hash = hashlib.sha256(content.encode()).hexdigest()[:12]
    sender = self.sender_identifier or "system"
    base_id = f"instagram:{self.conversation_id}:{ts_str}:{sender}:{content_hash}"
    occurrence = self.raw_metadata.get("occurrence", 1)
    return f"{base_id}:{occurrence}" if occurrence > 1 else base_id


@contextmanager
def old_version():
    """Import Instagram like any other platform, by folder name and sender."""
    with (
        patch("viewer.pipeline.coordinator.Platform", SimpleNamespace(INSTAGRAM=None)),
        patch("viewer.processors.instagram.id_of_folder", lambda name: name),
        patch.object(NormalizedMessage, "generate_canonical_id", old_message_id),
    ):
        yield


def import_with_old_version(archive: Archive, *exports: Path) -> None:
    """Import each export in a run of its own, a day apart."""
    with old_version():
        for export in exports:
            conn = sqlite3.connect(archive.path)
            with conn:
                conn.execute(
                    "UPDATE messages SET created_at = datetime(created_at, '-1 day')"
                )
                conn.execute(
                    "UPDATE import_log SET started_at = datetime(started_at, '-1 day')"
                )
            conn.close()
            archive.run(export)
    conn = sqlite3.connect(archive.path)
    conn.execute("DROP TABLE conversation_names")
    conn.execute("ALTER TABLE exports DROP COLUMN exported_at")
    conn.close()
