"""Contact statistics management."""

import logging

from viewer.db import get_connection, get_transaction

logger = logging.getLogger(__name__)


class ContactStats:
    """
    Manages denormalized contact statistics.
    
    Stats are recalculated:
    - After import completes
    - After merge/unmerge operations
    """
    
    def recalculate(self, contact_id: str) -> None:
        """
        Fully recalculate stats for a contact from messages.
        
        Counts messages sent by the contact (where they are the sender),
        not all messages in conversations they participate in.
        
        Args:
            contact_id: Contact to recalculate stats for
        """
        with get_transaction() as conn:
            conn.execute("""
                UPDATE contacts SET
                    message_count = COALESCE((
                        SELECT COUNT(*)
                        FROM messages m
                        JOIN contact_identities ci ON m.sender_identity_id = ci.id
                        WHERE ci.contact_id = ?
                    ), 0),
                    first_message_at = (
                        SELECT MIN(m.timestamp)
                        FROM messages m
                        JOIN contact_identities ci ON m.sender_identity_id = ci.id
                        WHERE ci.contact_id = ?
                    ),
                    last_message_at = (
                        SELECT MAX(m.timestamp)
                        FROM messages m
                        JOIN contact_identities ci ON m.sender_identity_id = ci.id
                        WHERE ci.contact_id = ?
                    ),
                    updated_at = datetime('now')
                WHERE id = ?
            """, (contact_id, contact_id, contact_id, contact_id))
    
    def recalculate_all(self) -> int:
        """
        Recalculate stats for all contacts.
        
        Returns:
            Number of contacts updated
        """
        with get_connection() as conn:
            contacts = conn.execute("SELECT id FROM contacts").fetchall()
        
        count = 0
        for contact in contacts:
            self.recalculate(contact['id'])
            count += 1
        
        logger.info(f"Recalculated stats for {count} contacts")
        return count
