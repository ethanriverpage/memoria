"""Keeps messages and conversations in step when identities change hands."""

import sqlite3

# Points 1:1 conversations at the most active participant who is not me
LINK_DMS = """
    UPDATE conversations
    SET contact_id = (
        SELECT ci.contact_id
        FROM conversation_participants cp
        JOIN contact_identities ci ON cp.identity_id = ci.id
        JOIN contacts c ON ci.contact_id = c.id
        WHERE cp.conversation_id = conversations.id
        AND c.is_me = 0
        AND ci.identity_value != 'unknown'
        -- The owner, under a name that is not linked to "Me"
        AND NOT EXISTS (
            SELECT 1 FROM conversation_names n
            WHERE n.conversation_id = cp.conversation_id
            AND n.identity_id = ci.id AND n.role = 'me'
        )
        ORDER BY (
            -- Older SQLite versions cannot see the updated table from in here
            SELECT COUNT(*) FROM messages m
            WHERE m.conversation_id = cp.conversation_id
            AND m.sender_identity_id = ci.id
        ) DESC, ci.id
        LIMIT 1
    ),
    updated_at = datetime('now')
    WHERE is_group = 0
"""


def relink_contacts(conn: sqlite3.Connection, *contact_ids: str) -> None:
    """
    Update what depends on who owns the identities of the given contacts.

    Call in the same transaction that moved identities or changed who is "Me".
    """
    marks = ",".join("?" * len(contact_ids))
    conversations = f"""
        SELECT cp.conversation_id
        FROM conversation_participants cp
        JOIN contact_identities ci ON ci.id = cp.identity_id
        WHERE ci.contact_id IN ({marks})
    """
    conn.execute(f"{LINK_DMS} AND id IN ({conversations})", contact_ids)

    # Messages sent by my identities are mine
    conn.execute(
        f"""UPDATE messages SET is_from_me = 1
            WHERE is_from_me = 0
            AND sender_identity_id IN (
                SELECT ci.id
                FROM contact_identities ci
                JOIN contacts c ON c.id = ci.contact_id
                WHERE c.is_me = 1 AND c.id IN ({marks})
            )""",
        contact_ids,
    )

    # Imported here because the pipeline package imports this one
    from viewer.pipeline.message_writer import CONVERSATION_STATS

    conn.execute(f"{CONVERSATION_STATS} WHERE id IN ({conversations})", contact_ids)
