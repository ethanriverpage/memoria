"""Contact merge and unmerge operations."""

import json
import logging
from typing import Optional
from uuid import uuid4

from viewer.db import get_connection, get_transaction
from .matcher import PLACEHOLDER_PATTERNS
from .normalizer import get_normalizer
from .ownership import relink_contacts

logger = logging.getLogger(__name__)


# Valid merge types for audit trail
MERGE_TYPE_AUTO_PHONE = "auto:phone"
MERGE_TYPE_AUTO_EMAIL = "auto:email"
MERGE_TYPE_AUTO_NAME = "auto:name"
MERGE_TYPE_AUTO_WEAVER = "auto:weaver"
MERGE_TYPE_MANUAL = "manual"
MERGE_TYPE_SUGGESTION = "suggestion"

# Triggered by values
TRIGGERED_BY_IMPORT = "import"
TRIGGERED_BY_USER = "user"

# Source priority for display_name_source and photo_source
# Higher value = higher priority (user-set data wins over vcard, which wins over import-derived)
SOURCE_PRIORITY = {'user': 3, 'vcard': 2, None: 1}


class ContactMerger:
    """
    Handles merge and unmerge operations on contacts.
    
    Merge: Combines two contacts into one
    Unmerge: Splits an identity into a new contact
    """
    
    def __init__(self):
        self._normalizer = get_normalizer()
    
    def merge(
        self, 
        source_id: str, 
        target_id: str,
        merge_type: str = MERGE_TYPE_MANUAL,
        reason: Optional[str] = None,
        triggered_by: str = TRIGGERED_BY_USER,
    ) -> str:
        """
        Merge source contact into target contact.
        
        All identities from source are moved to target.
        Source contact is deleted.
        Messages are NOT updated (they reference identities, not contacts).
        
        Args:
            source_id: Contact to merge from (will be deleted)
            target_id: Contact to merge into (will keep)
            merge_type: Type of merge for audit trail
            reason: Human-readable reason for merge
            triggered_by: Who triggered the merge ('import' or 'user')
            
        Returns:
            target_id (the merged contact)
            
        Raises:
            ValueError: If contacts don't exist or are the same
        """
        if source_id == target_id:
            raise ValueError("Cannot merge contact with itself")
        
        with get_transaction() as conn:
            # Verify both contacts exist and fetch data needed for priority comparison
            source = conn.execute(
                """SELECT id, display_name, display_name_source, is_me, 
                          message_count, first_message_at, last_message_at,
                          photo_data, photo_source
                   FROM contacts WHERE id = ?""",
                (source_id,)
            ).fetchone()
            target = conn.execute(
                """SELECT id, display_name, display_name_source, is_me,
                          photo_data, photo_source
                   FROM contacts WHERE id = ?""",
                (target_id,)
            ).fetchone()
            
            if not source:
                raise ValueError(f"Source contact not found: {source_id}")
            if not target:
                raise ValueError(f"Target contact not found: {target_id}")
            
            # Cannot merge "Me" contact into another
            if source['is_me'] and not target['is_me']:
                raise ValueError("Cannot merge 'Me' contact into non-Me contact")
            
            # Create snapshot of source contact before merge
            source_identities = conn.execute(
                """SELECT platform, identity_type, identity_value, display_name 
                   FROM contact_identities WHERE contact_id = ?""",
                (source_id,)
            ).fetchall()
            
            source_snapshot = {
                "id": source['id'],
                "display_name": source['display_name'],
                "display_name_source": source['display_name_source'],
                "photo_source": source['photo_source'],
                "message_count": source['message_count'],
                "first_message_at": source['first_message_at'],
                "last_message_at": source['last_message_at'],
                "identities": [
                    {
                        "platform": row['platform'],
                        "identity_type": row['identity_type'],
                        "identity_value": row['identity_value'],
                        "display_name": row['display_name'],
                    }
                    for row in source_identities
                ]
            }
            
            # Record merge in history BEFORE deleting source
            merge_history_id = str(uuid4())
            conn.execute(
                """INSERT INTO merge_history 
                   (id, source_contact_id, target_contact_id, merge_type, reason, source_snapshot, triggered_by, merged_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
                (merge_history_id, source_id, target_id, merge_type, reason, json.dumps(source_snapshot), triggered_by)
            )
            
            # Move all identities from source to target
            conn.execute(
                "UPDATE contact_identities SET contact_id = ? WHERE contact_id = ?",
                (target_id, source_id)
            )
            
            # Update conversations that reference the source contact to point to target
            # (DM conversations have contact_id linking to the other party)
            conn.execute(
                "UPDATE conversations SET contact_id = ? WHERE contact_id = ?",
                (target_id, source_id)
            )
            
            # Update target contact stats by combining
            conn.execute("""
                UPDATE contacts SET
                    message_count = (
                        SELECT COALESCE(SUM(c.message_count), 0)
                        FROM (SELECT ? as id UNION SELECT ? as id) ids
                        JOIN contacts c ON c.id = ids.id
                    ),
                    first_message_at = (
                        SELECT MIN(first_message_at) 
                        FROM contacts 
                        WHERE id IN (?, ?)
                    ),
                    last_message_at = (
                        SELECT MAX(last_message_at)
                        FROM contacts
                        WHERE id IN (?, ?)
                    ),
                    updated_at = datetime('now')
                WHERE id = ?
            """, (source_id, target_id, source_id, target_id, source_id, target_id, target_id))
            
            # Preserve best display_name based on source priority
            source_name_priority = SOURCE_PRIORITY.get(source['display_name_source'], 1)
            target_name_priority = SOURCE_PRIORITY.get(target['display_name_source'], 1)
            
            if source['display_name'] and (
                source_name_priority > target_name_priority or not target['display_name']
            ):
                # Source has higher-priority name, update target
                collapsed_name = None
                if source['display_name']:
                    collapsed_name = self._normalizer.collapse_for_matching(source['display_name'])
                    if len(collapsed_name) < 4:
                        collapsed_name = None
                conn.execute(
                    """UPDATE contacts 
                       SET display_name = ?, display_name_source = ?, collapsed_name = ?
                       WHERE id = ?""",
                    (source['display_name'], source['display_name_source'], collapsed_name, target_id)
                )
                logger.debug(f"Preserved higher-priority display_name from source contact {source_id}")
            
            # Preserve best photo based on source priority
            source_photo_priority = SOURCE_PRIORITY.get(source['photo_source'], 1)
            target_photo_priority = SOURCE_PRIORITY.get(target['photo_source'], 1)
            
            if source['photo_data'] and (
                source_photo_priority > target_photo_priority or not target['photo_data']
            ):
                # Source has higher-priority photo, update target
                conn.execute(
                    """UPDATE contacts 
                       SET photo_data = ?, photo_source = ?
                       WHERE id = ?""",
                    (source['photo_data'], source['photo_source'], target_id)
                )
                logger.debug(f"Preserved higher-priority photo from source contact {source_id}")
            
            self._move_rejections(conn, source_id, target_id)
            
            # Delete source contact
            conn.execute("DELETE FROM contacts WHERE id = ?", (source_id,))
            
            # Remove any suggested matches involving source
            conn.execute("""
                DELETE FROM suggested_matches 
                WHERE contact_a_id = ? OR contact_b_id = ?
            """, (source_id, source_id))
            
            relink_contacts(conn, target_id)
            
            logger.info(f"Merged contact {source_id} into {target_id} (type={merge_type}, triggered_by={triggered_by})")
        
        return target_id
    
    @staticmethod
    def _move_rejections(conn, source_id: str, target_id: str) -> None:
        """Keep that the source is not the same as others, now for the target."""
        ids = {"source": source_id, "target": target_id}
        conn.execute(
            """DELETE FROM suggested_matches
               WHERE :target IN (contact_a_id, contact_b_id)
               AND (CASE contact_a_id WHEN :target THEN contact_b_id ELSE contact_a_id END) IN (
                   SELECT CASE contact_a_id WHEN :source THEN contact_b_id ELSE contact_a_id END
                   FROM suggested_matches
                   WHERE status = 'rejected' AND :source IN (contact_a_id, contact_b_id)
               )""",
            ids,
        )
        for side, other in (("contact_a_id", "contact_b_id"), ("contact_b_id", "contact_a_id")):
            conn.execute(
                f"""UPDATE suggested_matches SET {side} = :target
                    WHERE status = 'rejected' AND {side} = :source AND {other} != :target""",
                ids,
            )
    
    def unmerge(
        self,
        contact_id: str,
        identity_id: str,
        new_display_name: Optional[str] = None,
    ) -> str:
        """
        Split an identity off into a new contact.
        
        Args:
            contact_id: Contact to split from
            identity_id: Identity to move to new contact
            new_display_name: Optional name for new contact
            
        Returns:
            ID of newly created contact
            
        Raises:
            ValueError: If contact/identity not found or is only identity
        """
        with get_transaction() as conn:
            # Verify identity exists and belongs to contact
            identity = conn.execute(
                """SELECT id, contact_id, platform, identity_value, display_name 
                   FROM contact_identities WHERE id = ?""",
                (identity_id,)
            ).fetchone()
            
            if not identity:
                raise ValueError(f"Identity not found: {identity_id}")
            if identity['contact_id'] != contact_id:
                raise ValueError(f"Identity {identity_id} does not belong to contact {contact_id}")
            
            # Check this isn't the only identity
            count = conn.execute(
                "SELECT COUNT(*) as cnt FROM contact_identities WHERE contact_id = ?",
                (contact_id,)
            ).fetchone()['cnt']
            
            if count <= 1:
                raise ValueError("Cannot unmerge the only identity from a contact")
            
            # Create new contact
            new_contact_id = str(uuid4())
            display_name = new_display_name or identity['display_name'] or identity['identity_value']
            # If user provided a name, mark as 'user', otherwise NULL (derived from identity)
            display_name_source = 'user' if new_display_name else None
            
            # Compute collapsed name for fuzzy matching
            collapsed_name = None
            if display_name:
                collapsed_name = self._normalizer.collapse_for_matching(display_name)
                if len(collapsed_name) < 4:
                    collapsed_name = None
            
            conn.execute(
                """INSERT INTO contacts (id, display_name, display_name_source, collapsed_name, created_at, updated_at)
                   VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))""",
                (new_contact_id, display_name, display_name_source, collapsed_name)
            )
            
            # What this identity sent is no longer mine if it is split from "Me"
            conn.execute(
                """UPDATE messages SET is_from_me = 0
                   WHERE sender_identity_id = ?
                   AND EXISTS (SELECT 1 FROM contacts WHERE id = ? AND is_me = 1)""",
                (identity_id, contact_id)
            )
            
            # Move identity to new contact
            conn.execute(
                "UPDATE contact_identities SET contact_id = ? WHERE id = ?",
                (new_contact_id, identity_id)
            )
            relink_contacts(conn, contact_id, new_contact_id)
            
            # Remember the decision, or the next import would merge them again
            conn.execute(
                """INSERT INTO suggested_matches
                   (id, contact_a_id, contact_b_id, confidence, reason, status, resolved_at)
                   VALUES (?, ?, ?, 0, 'Split by user', 'rejected', datetime('now'))""",
                (str(uuid4()), contact_id, new_contact_id)
            )
            
            # Recalculate stats for both contacts
            self._recalculate_contact_stats(conn, contact_id)
            self._recalculate_contact_stats(conn, new_contact_id)
            
            logger.info(f"Unmerged identity {identity_id} from {contact_id} into new contact {new_contact_id}")
        
        return new_contact_id
    
    def _recalculate_contact_stats(self, conn, contact_id: str) -> None:
        """
        Recalculate message stats for a contact.
        
        Args:
            conn: Database connection (within transaction)
            contact_id: Contact to recalculate stats for
        """
        conn.execute("""
            UPDATE contacts SET
                message_count = COALESCE((
                    SELECT COUNT(DISTINCT m.id)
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
    
    def consolidate_by_name(self) -> dict:
        """
        Merge all contacts with the exact same display name.
        
        This is a cleanup operation that finds contacts with identical names
        and merges them into one. Useful for fixing data that was imported
        before auto-merge by name was implemented.
        
        Returns:
            Dict with consolidation stats
        """
        stats = {
            "groups_found": 0,
            "contacts_merged": 0,
            "contacts_remaining": 0,
        }
        
        # Find all duplicate name groups
        with get_connection() as conn:
            # Get names that appear more than once (case-insensitive)
            duplicate_names = conn.execute("""
                SELECT LOWER(TRIM(display_name)) as normalized_name, 
                       COUNT(*) as cnt
                FROM contacts 
                WHERE display_name IS NOT NULL 
                AND display_name != ''
                AND is_me = FALSE
                GROUP BY LOWER(TRIM(display_name))
                HAVING COUNT(*) > 1
            """).fetchall()
            
            stats["groups_found"] = len(duplicate_names)
            
            for row in duplicate_names:
                normalized_name = row['normalized_name']
                
                # "Deleted User" and the like are different people
                if any(pattern.search(normalized_name) for pattern in PLACEHOLDER_PATTERNS):
                    continue
                
                # Get all contacts with this name
                contacts = conn.execute("""
                    SELECT id, display_name, message_count
                    FROM contacts 
                    WHERE LOWER(TRIM(display_name)) = ?
                    AND is_me = FALSE
                    ORDER BY message_count DESC, created_at ASC
                """, (normalized_name,)).fetchall()
                
                if len(contacts) < 2:
                    continue
                
                # Keep the one with most messages (or oldest if tied)
                target_id = contacts[0]['id']
                
                # Merge all others into it
                for contact in contacts[1:]:
                    try:
                        self.merge(
                            contact['id'], 
                            target_id,
                            merge_type=MERGE_TYPE_AUTO_NAME,
                            reason=f"Exact name match: '{normalized_name}'",
                            triggered_by=TRIGGERED_BY_USER,
                        )
                        stats["contacts_merged"] += 1
                    except Exception as e:
                        logger.warning(f"Failed to merge contact {contact['id']}: {e}")
        
        # Count remaining contacts
        with get_connection() as conn:
            remaining = conn.execute(
                "SELECT COUNT(*) as cnt FROM contacts WHERE is_me = FALSE"
            ).fetchone()
            stats["contacts_remaining"] = remaining['cnt']
        
        logger.info(
            f"Consolidation complete: {stats['groups_found']} duplicate groups, "
            f"{stats['contacts_merged']} contacts merged"
        )
        
        return stats

