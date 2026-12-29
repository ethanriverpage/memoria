"""Full reimport workflow."""

import logging

from viewer.db import get_transaction

logger = logging.getLogger(__name__)


class ReimportHandler:
    """
    Handles full reimport (wipe and rebuild) workflow.
    
    Full reimport:
    1. Deletes all messages, conversations, attachments, photos and videos
    2. Preserves contacts (manual work)
    3. Re-runs import from scratch
    """
    
    def clear_message_data(self) -> dict:
        """
        Clear all message data while preserving contacts.
        
        Returns:
            Dict with counts of deleted records
        """
        stats = {}
        
        with get_transaction() as conn:
            # Count before deletion
            stats['attachments'] = conn.execute(
                "SELECT COUNT(*) FROM attachments"
            ).fetchone()[0]
            stats['messages'] = conn.execute(
                "SELECT COUNT(*) FROM messages"
            ).fetchone()[0]
            stats['conversations'] = conn.execute(
                "SELECT COUNT(*) FROM conversations"
            ).fetchone()[0]
            stats['participants'] = conn.execute(
                "SELECT COUNT(*) FROM conversation_participants"
            ).fetchone()[0]
            
            stats['media_items'] = conn.execute(
                "SELECT COUNT(*) FROM media_items"
            ).fetchone()[0]
            
            # Delete in correct order (respect foreign keys)
            conn.execute("DELETE FROM media_items")
            conn.execute("DELETE FROM attachments")
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM conversation_participants")
            conn.execute("DELETE FROM conversations")
            conn.execute("DELETE FROM exports")
            
            # Reset contact message stats (but keep contacts)
            conn.execute("""
                UPDATE contacts SET 
                    message_count = 0,
                    first_message_at = NULL,
                    last_message_at = NULL,
                    updated_at = datetime('now')
            """)
            
            # Clear suggested matches that are still pending (will be regenerated)
            conn.execute("DELETE FROM suggested_matches WHERE status = 'pending'")
        
        logger.info(
            f"Cleared message data: {stats['messages']} messages, "
            f"{stats['conversations']} conversations, {stats['attachments']} attachments, "
            f"{stats['media_items']} other photos and videos"
        )
        
        return stats
    
    def full_clear(self) -> dict:
        """
        Perform full data clear for reimport.
        
        Returns:
            Combined stats from all clear operations
        """
        # Clear message data
        stats = self.clear_message_data()
        
        return stats
