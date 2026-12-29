"""Message writer - batch write messages to SQLite."""

import json
import logging
import sqlite3
from datetime import timezone
from typing import Optional
from uuid import uuid4

from viewer.contacts.ownership import LINK_DMS
from viewer.db import get_connection, get_transaction, Attachment, ImportLog
from viewer.db.enums import Platform
from viewer.processors.types import NormalizedConversation, NormalizedMessage

logger = logging.getLogger(__name__)

INSERT_MESSAGE = """
    INSERT INTO messages 
    (id, platform, platform_id, conversation_id, sender_identity_id,
     export_id, timestamp, message_type, text, is_from_me, 
     reaction_type, reaction_target_id, system_action, 
     dedup_key, raw_metadata, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
"""

INSERT_ATTACHMENT = """
    INSERT INTO attachments
    (id, message_id, source_path, original_filename, mime_type,
     size_bytes, width, height, duration_ms, is_missing, checksum, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
"""

# Positions in the queued tuples, matching the statements above
MESSAGE_ID = 0
MESSAGE_DEDUP_KEY = 13
ATTACHMENT_MESSAGE_ID = 1

# The preview and its sender come from the same message: the newest one that
# is not a reaction or group event. U+FFFC stands for an inline attachment.
CONVERSATION_STATS = """
    UPDATE conversations SET
        (message_count, first_message_at, last_message_at) = (
            SELECT COUNT(*), MIN(timestamp), MAX(timestamp)
            FROM messages m WHERE m.conversation_id = conversations.id
        ),
        (last_message_preview, last_message_is_from_me) = (
            SELECT
                COALESCE(
                    NULLIF(SUBSTR(TRIM(REPLACE(m.text, char(65532), '')), 1, 100), ''),
                    CASE m.message_type
                        WHEN 'media' THEN 'Attachment'
                        WHEN 'sticker' THEN 'Sticker'
                        WHEN 'audio' THEN 'Voice message'
                        WHEN 'share' THEN 'Shared content'
                    END
                ),
                m.is_from_me
            FROM messages m
            WHERE m.conversation_id = conversations.id
            AND m.message_type NOT IN ('reaction', 'system')
            ORDER BY m.timestamp DESC, m.id DESC LIMIT 1
        ),
        updated_at = datetime('now')
"""


class MessageWriter:
    """
    Handles batch writing of messages to SQLite.
    
    Buffers writes and commits in batches for performance.
    """
    
    def __init__(self):
        self._pending_messages: list[tuple] = []
        self._pending_message_ids: set[str] = set()
        self._pending_attachments: list[tuple] = []
        self._conversation_cache: dict[str, str] = {}  # platform_id -> id
    
    def exists(self, canonical_id: str) -> bool:
        """
        Check if a message with this ID already exists.
        
        Args:
            canonical_id: Canonical message ID
            
        Returns:
            True if message exists
        """
        with get_connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM messages WHERE id = ?",
                (canonical_id,)
            ).fetchone()
            return row is not None
    
    def ensure_conversation(
        self, conv: NormalizedConversation, export_id: Optional[str] = None
    ) -> str:
        """
        Ensure conversation exists, return its ID.
        
        Creates the conversation if it doesn't exist. If it does, fills in a
        name, photo or group flag that was not known when it was created.
        
        Args:
            conv: Normalized conversation data
            export_id: Optional export ID for source tracking
            
        Returns:
            Conversation ID
        """
        cache_key = f"{conv.platform.value}:{conv.platform_id}"
        
        with get_connection() as conn:
            # Check if exists
            row = conn.execute(
                "SELECT id FROM conversations WHERE platform = ? AND platform_id = ?",
                (conv.platform.value, conv.platform_id)
            ).fetchone()
            
            if row:
                conv_id = row['id']
                if conv.name or conv.is_group or conv.photo_data:
                    conn.execute(
                        """UPDATE conversations SET
                               name = COALESCE(name, ?),
                               photo_data = COALESCE(photo_data, ?),
                               is_group = is_group OR ?,
                               contact_id = CASE WHEN ? THEN NULL ELSE contact_id END
                           WHERE id = ?""",
                        (conv.name, conv.photo_data, conv.is_group, conv.is_group, conv_id)
                    )
                    conn.commit()
            else:
                # Create new conversation with photo_data if available
                conv_id = str(uuid4())
                
                conn.execute(
                    """
                    INSERT INTO conversations 
                    (id, platform, platform_id, name, is_group, photo_data, export_id, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                    """,
                    (conv_id, conv.platform.value, conv.platform_id, conv.name, conv.is_group, conv.photo_data, export_id)
                )
                
                conn.commit()
                logger.debug(f"Created conversation: {conv.platform.value}:{conv.platform_id} -> {conv_id}")
            
            self._conversation_cache[cache_key] = conv_id
            return conv_id
    
    def write(
        self,
        canonical_id: str,
        message: NormalizedMessage,
        sender_identity_id: Optional[str],
        attachments: list[Attachment],
        dedup_key: Optional[str] = None,
        export_id: Optional[str] = None,
    ) -> None:
        """
        Queue a message for writing.
        
        Call commit() to actually write to database.
        
        Args:
            canonical_id: Canonical message ID
            message: Normalized message data
            sender_identity_id: Resolved sender identity ID
            attachments: Processed attachments
            dedup_key: Optional cross-account dedup key for group messages
            export_id: Optional export ID for source tracking
        """
        # Get conversation ID
        conv_cache_key = f"{message.platform.value}:{message.conversation_id}"
        conv_id = self._conversation_cache.get(conv_cache_key)
        
        if conv_id is None:
            # Create minimal conversation record
            conv = NormalizedConversation(
                platform=message.platform,
                platform_id=message.conversation_id,
            )
            conv_id = self.ensure_conversation(conv, export_id=export_id)
        
        # Convert platform-specific reaction target to canonical ID
        # Only set if target exists or is being inserted in this batch
        reaction_target_canonical = None
        raw_metadata = message.raw_metadata
        if message.reaction_target_id:
            candidate_id = self._to_canonical_id(
                message.platform, message.reaction_target_id
            )
            # Check if target exists in database or current batch
            if self._reaction_target_exists(candidate_id):
                reaction_target_canonical = candidate_id
            else:
                # The target may still arrive in a later batch or export, so
                # remember it for link_unresolved_reactions()
                raw_metadata = {**raw_metadata, "unresolved_reaction_target": candidate_id}
                logger.debug(f"Reaction target {candidate_id} not found yet")
        
        # Timestamps are compared as text, so they must share one offset
        timestamp = message.timestamp
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        timestamp = timestamp.astimezone(timezone.utc)
        
        # Queue message
        self._pending_messages.append((
            canonical_id,
            message.platform.value,
            message.platform_id,
            conv_id,
            sender_identity_id,
            export_id,
            timestamp.isoformat(),
            message.message_type.value,
            message.text,
            message.is_from_me,
            message.reaction_type,
            reaction_target_canonical,
            message.system_action.value if message.system_action else None,
            dedup_key,
            json.dumps(raw_metadata) if raw_metadata else None,
        ))
        self._pending_message_ids.add(canonical_id)
        
        # Queue attachments
        for att in attachments:
            att.message_id = canonical_id
            self._pending_attachments.append(self._attachment_row(canonical_id, att))
    
    @staticmethod
    def _attachment_row(message_id: str, att: Attachment) -> tuple:
        """Return the values for INSERT_ATTACHMENT."""
        return (
            att.id,
            message_id,
            att.source_path,
            att.original_filename,
            att.mime_type,
            att.size_bytes,
            att.width,
            att.height,
            att.duration_ms,
            att.is_missing,
            att.checksum,
        )
    
    def add_attachment(
        self, conn: sqlite3.Connection, message_id: str, attachment: Attachment
    ) -> None:
        """Add an attachment to a message that is already in the database."""
        conn.execute(INSERT_ATTACHMENT, self._attachment_row(message_id, attachment))
    
    def commit(self) -> list[tuple[str, Optional[str]]]:
        """
        Commit all pending writes to the database.
        
        If the batch is refused, retries message by message so that one bad
        row does not take the rest of the batch with it.
        
        Returns:
            (canonical ID, dedup key) of each message that could not be written
        """
        messages, attachments = self._pending_messages, self._pending_attachments
        self.discard_pending()
        
        if not messages:
            return []
        
        try:
            with get_transaction() as conn:
                conn.executemany(INSERT_MESSAGE, messages)
                conn.executemany(INSERT_ATTACHMENT, attachments)
            logger.debug(f"Committed {len(messages)} messages, {len(attachments)} attachments")
            return []
        except sqlite3.Error as e:
            logger.warning(f"Batch of {len(messages)} refused ({e}), writing one by one")
        
        attachments_by_message: dict[str, list[tuple]] = {}
        for attachment in attachments:
            attachments_by_message.setdefault(
                attachment[ATTACHMENT_MESSAGE_ID], []
            ).append(attachment)
        
        failed = []
        for message in messages:
            canonical_id = message[MESSAGE_ID]
            try:
                with get_transaction() as conn:
                    conn.execute(INSERT_MESSAGE, message)
                    conn.executemany(
                        INSERT_ATTACHMENT, attachments_by_message.get(canonical_id, [])
                    )
            except sqlite3.Error as e:
                logger.warning(f"Could not write message {canonical_id}: {e}")
                failed.append((canonical_id, message[MESSAGE_DEDUP_KEY]))
        return failed
    
    def discard_pending(self) -> None:
        """Forget queued writes without committing them."""
        self._pending_messages = []
        self._pending_attachments = []
        self._pending_message_ids = set()
    
    def clear_cache(self) -> None:
        """Forget queued writes and known conversation IDs."""
        self.discard_pending()
        self._conversation_cache.clear()
    
    def clear_all(self) -> None:
        """Clear all message data for full reimport."""
        with get_transaction() as conn:
            conn.execute("DELETE FROM media_items")
            conn.execute("DELETE FROM attachments")
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM conversation_participants")
            conn.execute("DELETE FROM conversations")
            conn.execute("DELETE FROM exports")
            # Keep contacts - preserve manual work
            logger.info("Cleared all message data")
        
        self.clear_cache()
    
    def save_import_log(self, import_log: ImportLog) -> None:
        """
        Save or update import log.
        
        Args:
            import_log: Import log to save
        """
        with get_transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO import_log
                (id, started_at, completed_at, status, export_paths,
                 messages_added, messages_skipped, messages_failed,
                 contacts_created, contacts_merged, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    import_log.id,
                    import_log.started_at.isoformat(),
                    import_log.completed_at.isoformat() if import_log.completed_at else None,
                    import_log.status.value,
                    json.dumps(import_log.export_paths),
                    import_log.messages_added,
                    import_log.messages_skipped,
                    import_log.messages_failed,
                    import_log.contacts_created,
                    import_log.contacts_merged,
                    import_log.error_message,
                )
            )
    
    def update_conversation_stats(self, conversation_id: str) -> None:
        """
        Update denormalized stats for a conversation.
        
        Args:
            conversation_id: Conversation to update
        """
        with get_transaction() as conn:
            conn.execute(f"{CONVERSATION_STATS} WHERE id = ?", (conversation_id,))
    
    def update_all_conversation_stats(self) -> None:
        """Update denormalized stats for all conversations in a single query."""
        with get_transaction() as conn:
            conn.execute(CONVERSATION_STATS)
        logger.info("Updated stats for all conversations")
    
    def populate_conversation_participants(self) -> int:
        """
        Populate conversation_participants from messages table.
        
        This derives participants from the actual messages in each conversation,
        linking conversations to the contact identities of their senders.
        
        Returns:
            Number of participant records created
        """
        with get_transaction() as conn:
            # Insert unique (conversation_id, identity_id) pairs from messages
            # that don't already exist in conversation_participants
            result = conn.execute(
                """
                INSERT OR IGNORE INTO conversation_participants (id, conversation_id, identity_id)
                SELECT 
                    lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || 
                          substr(hex(randomblob(2)),2) || '-' || 
                          substr('89ab', abs(random()) % 4 + 1, 1) || 
                          substr(hex(randomblob(2)),2) || '-' || 
                          hex(randomblob(6))) as id,
                    m.conversation_id,
                    m.sender_identity_id
                FROM messages m
                WHERE m.sender_identity_id IS NOT NULL
                GROUP BY m.conversation_id, m.sender_identity_id
                """
            )
            count = result.rowcount
        
        logger.info(f"Populated {count} conversation participants")
        return count

    def link_dm_conversations_to_contacts(self) -> int:
        """
        Link DM conversations to their contact.
        
        For 1:1 (non-group) conversations, sets contact_id to the non-me
        participant's contact. This enables contact-based filtering and
        grouping of DM conversations.
        
        Returns:
            Number of conversations updated
        """
        with get_transaction() as conn:
            result = conn.execute(f"{LINK_DMS} AND contact_id IS NULL")
            count = result.rowcount
        
        logger.info(f"Linked {count} DM conversations to contacts")
        return count
    
    def link_unresolved_reactions(self) -> int:
        """
        Link reactions that were imported before the message they react to.
        
        Returns:
            Number of reactions linked
        """
        with get_transaction() as conn:
            count = conn.execute(
                """
                UPDATE messages
                SET reaction_target_id = json_extract(raw_metadata, '$.unresolved_reaction_target'),
                    raw_metadata = json_remove(raw_metadata, '$.unresolved_reaction_target')
                WHERE message_type = 'reaction'
                AND reaction_target_id IS NULL
                AND json_extract(raw_metadata, '$.unresolved_reaction_target')
                    IN (SELECT id FROM messages)
                """
            ).rowcount
        
        if count:
            logger.info(f"Linked {count} reactions to messages imported after them")
        return count
    
    def _to_canonical_id(self, platform: Platform, platform_id: str) -> str:
        """
        Convert a platform-specific ID to a canonical message ID.
        
        Args:
            platform: The message platform
            platform_id: Platform-specific message ID (e.g., iMessage GUID)
            
        Returns:
            Canonical ID (e.g., "imessage:GUID")
        """
        if platform == Platform.IMESSAGE:
            return f"imessage:{platform_id}"
        elif platform == Platform.GOOGLE_CHAT:
            return f"google_chat:{platform_id}"
        elif platform == Platform.SNAPCHAT:
            return f"snapchat:{platform_id}"
        elif platform == Platform.INSTAGRAM:
            return f"instagram:{platform_id}"
        else:
            return f"{platform.value}:{platform_id}"
    
    def _reaction_target_exists(self, canonical_id: str) -> bool:
        """
        Check if a reaction target message exists.
        
        Checks both the database and the pending batch.
        
        Args:
            canonical_id: Canonical message ID to check
            
        Returns:
            True if the target exists
        """
        # Check pending batch first (for reactions in same batch as target)
        if canonical_id in self._pending_message_ids:
            return True
        
        # Check database
        with get_connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM messages WHERE id = ?",
                (canonical_id,)
            ).fetchone()
            return row is not None

