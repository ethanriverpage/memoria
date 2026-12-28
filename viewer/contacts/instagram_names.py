"""Keep one contact for a person whose name on Instagram changed."""

import logging
import sqlite3
from typing import TYPE_CHECKING, Dict, List, Set, Tuple

from viewer.db import get_connection, get_transaction
from viewer.processors.instagram_ids import (
    DELETED_USER,
    conversation_id,
    deleted_user_id,
)

from .merger import MERGE_TYPE_AUTO_NAME, TRIGGERED_BY_IMPORT, ContactMerger
from .normalizer import get_normalizer

if TYPE_CHECKING:
    from viewer.pipeline.instagram_matching import People

logger = logging.getLogger(__name__)

# What the user decided about a contact is never changed here
_CHOSEN = """(
    COALESCE(c.display_name_source, 'import') != 'import'
    OR EXISTS (SELECT 1 FROM merge_history h
               WHERE h.target_contact_id = c.id AND h.triggered_by = 'user')
)"""


class NameLinker:
    """
    Collects names of the same person, and links their contacts at the end.

    Only then is it known which names an export has in all its conversations.
    """

    def __init__(self) -> None:
        self._pairs: List[Tuple[str, str]] = []
        self._seen: Set[str] = set()
        self._senders: List[Tuple[str, str, str]] = []

    def rename_sender(self, message_id: str, name: str, newer: str) -> None:
        """Use a newer identity for a message, if both get the same contact."""
        self._senders.append((newer, message_id, name))

    def add(self, people: "People", identities: Dict[str, str]) -> None:
        """Note who has several names in a conversation, if that is certain."""
        for names in people.groups():
            known = sorted(n for n in names if n in identities)
            if names & people.me or len(known) < 2 or not people.is_sure(known[0]):
                continue
            self._pairs += [(identities[known[0]], identities[n]) for n in known[1:]]
            self._seen.update(identities[n] for n in known)

    def link(self) -> int:
        """Merge the contacts, and show the newest names. Return how many merged."""
        merged = 0
        for one, two in dict.fromkeys(self._pairs):
            merged += _merge(one, two)
        with get_transaction() as conn:
            self._rename_senders(conn)
            contacts = {
                conn.execute(
                    "SELECT contact_id FROM contact_identities WHERE id = ?",
                    (identity,),
                ).fetchone()[0]
                for identity in self._seen
            }
            for contact in sorted(contacts):
                _show_newest_name(conn, contact)
        self._pairs, self._seen, self._senders = [], set(), []
        return merged

    def _rename_senders(self, conn: sqlite3.Connection) -> None:
        same = {
            pair
            for pair in {(newer, old) for newer, _, old in self._senders}
            if conn.execute(
                """SELECT COUNT(DISTINCT contact_id) = 1 FROM contact_identities
                   WHERE id IN (?, ?)""",
                pair,
            ).fetchone()[0]
        }
        senders = [s for s in self._senders if (s[0], s[2]) in same]
        conn.executemany(
            "UPDATE messages SET sender_identity_id = ? WHERE id = ? AND sender_identity_id = ?",
            senders,
        )
        # The old name is no longer a participant if nothing is left from it
        conn.executemany(
            """DELETE FROM conversation_participants
               WHERE identity_id = ?1
               AND EXISTS (SELECT 1 FROM conversation_participants p
                           WHERE p.conversation_id = conversation_participants.conversation_id
                           AND p.identity_id = ?2)
               AND NOT EXISTS (SELECT 1 FROM messages m
                               WHERE m.conversation_id = conversation_participants.conversation_id
                               AND m.sender_identity_id = ?1)""",
            [(old, newer) for newer, old in sorted(same)],
        )


def merge_deleted_users() -> None:
    """
    Name deleted users after the thread number, not after a folder.

    Older versions made one for each name that the folder had.
    """
    with get_connection() as conn:
        rows = conn.execute(
            f"""SELECT i.id, i.identity_value, i.contact_id, {_CHOSEN} AS chosen
                FROM contact_identities i JOIN contacts c ON c.id = i.contact_id
                WHERE i.platform = 'instagram' AND i.identity_value LIKE ?
                ORDER BY chosen DESC, c.message_count DESC, i.id""",
            (f"{DELETED_USER}%",),
        ).fetchall()
    by_name: Dict[str, List[sqlite3.Row]] = {}
    for row in rows:
        folder = row["identity_value"][len(DELETED_USER) :]
        by_name.setdefault(deleted_user_id(conversation_id(folder)), []).append(row)
    for name, (kept, *others) in by_name.items():
        for other in others:
            if not _merge(kept["id"], other["id"]):
                with get_connection() as conn:
                    contacts = conn.execute(
                        """SELECT COUNT(DISTINCT contact_id) FROM contact_identities
                           WHERE id IN (?, ?)""",
                        (kept["id"], other["id"]),
                    ).fetchone()[0]
                if contacts > 1:
                    continue  # The user has two contacts for them
            with get_transaction() as conn:
                _replace_identity(conn, other["id"], kept["id"])
        with get_transaction() as conn:
            # Still there if the user has another contact for it
            taken = conn.execute(
                """SELECT 1 FROM contact_identities WHERE platform = 'instagram'
                   AND identity_value = ? AND id != ?""",
                (name, kept["id"]),
            ).fetchone()
            if not taken:
                conn.execute(
                    "UPDATE contact_identities SET identity_value = ? WHERE id = ?",
                    (name, kept["id"]),
                )


def _replace_identity(conn: sqlite3.Connection, old: str, new: str) -> None:
    for column in ("sender_identity_id", "source_identity_id"):
        conn.execute(f"UPDATE messages SET {column} = ? WHERE {column} = ?", (new, old))
    for table in ("conversation_participants", "conversation_names"):
        conn.execute(
            f"UPDATE OR IGNORE {table} SET identity_id = ? WHERE identity_id = ?",
            (new, old),
        )
        conn.execute(f"DELETE FROM {table} WHERE identity_id = ?", (old,))
    conn.execute("DELETE FROM contact_identities WHERE id = ?", (old,))


def _merge(one: str, two: str) -> bool:
    """Merge the contacts of two identities, unless something speaks against it."""
    with get_connection() as conn:
        rows = conn.execute(
            f"""SELECT DISTINCT c.id, c.is_me, {_CHOSEN} AS chosen, c.message_count
                FROM contact_identities i JOIN contacts c ON c.id = i.contact_id
                WHERE i.id IN (?, ?) ORDER BY chosen DESC, c.created_at, c.id""",
            (one, two),
        ).fetchall()
        if len(rows) < 2 or rows[0]["is_me"] or rows[1]["is_me"] or rows[1]["chosen"]:
            return False
        target, source = rows[0]["id"], rows[1]["id"]
        # The user split them, or said that they are not the same
        if conn.execute(
            """SELECT 1 FROM suggested_matches WHERE status = 'rejected'
               AND contact_a_id IN (?, ?) AND contact_b_id IN (?, ?)""",
            (target, source, target, source),
        ).fetchone():
            return False
        # Somewhere else, one export has both names: another person has one of them
        if conn.execute(
            """SELECT 1 FROM conversation_names a JOIN conversation_names b
                   ON b.export_id = a.export_id
               WHERE a.identity_id = ? AND b.identity_id = ? LIMIT 1""",
            (one, two),
        ).fetchone():
            return False
    ContactMerger().merge(
        source,
        target,
        merge_type=MERGE_TYPE_AUTO_NAME,
        reason="Changed their name on Instagram",
        triggered_by=TRIGGERED_BY_IMPORT,
    )
    return True


def _show_newest_name(conn: sqlite3.Connection, contact_id: str) -> None:
    """Show the name from the newest export, unless the user chose another one."""
    contact = conn.execute(
        f"""SELECT c.display_name FROM contacts c
            WHERE c.id = ? AND c.is_me = 0 AND NOT {_CHOSEN}
            AND NOT EXISTS (SELECT 1 FROM contact_identities i
                            WHERE i.contact_id = c.id AND i.platform != 'instagram')""",
        (contact_id,),
    ).fetchone()
    if contact is None:
        return
    names = conn.execute(
        """SELECT i.identity_value, COALESCE(i.display_name, i.identity_value) AS shown,
                  MAX(COALESCE(e.exported_at, '') || ' ' || e.path) AS used
           FROM contact_identities i
           JOIN conversation_names n ON n.identity_id = i.id
           JOIN exports e ON e.id = n.export_id
           WHERE i.contact_id = ? GROUP BY i.id""",
        (contact_id,),
    ).fetchall()
    if not names:
        return
    newest = max(
        names,
        key=lambda n: (
            not n["identity_value"].startswith(DELETED_USER),
            n["used"],
            n["identity_value"],
        ),
    )
    if newest["shown"] == contact["display_name"]:
        return
    collapsed = get_normalizer().collapse_for_matching(newest["shown"])
    conn.execute(
        """UPDATE contacts SET display_name = ?, collapsed_name = ?,
               updated_at = datetime('now') WHERE id = ?""",
        (newest["shown"], collapsed if len(collapsed) >= 4 else None, contact_id),
    )
