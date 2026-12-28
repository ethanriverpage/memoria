"""Main contact service - public API for contact operations."""

import logging
from uuid import uuid4
from typing import Optional, Sequence

from viewer.db import (
    get_connection,
    get_transaction,
    ContactWithIdentities,
    ContactIdentity,
)
from viewer.db.enums import Platform
from .display_name import DisplayNameResolver
from .matcher import ContactMatcher
from .merger import ContactMerger
from .normalizer import get_normalizer
from .ownership import relink_contacts
from .stats import ContactStats
from .vcard_importer import VCardImporter

logger = logging.getLogger(__name__)


class ContactService:
    """Main service for contact operations: CRUD, merge/unmerge, suggested matches, vCard import."""

    def __init__(self):
        self.normalizer = get_normalizer()
        self.matcher = ContactMatcher()
        self.merger = ContactMerger()
        self.stats = ContactStats()
        self.display_name_resolver = DisplayNameResolver()
        self.vcard_importer = VCardImporter()

    # READ OPERATIONS

    def get_contact(self, contact_id: str) -> Optional[ContactWithIdentities]:
        """Get contact with all identities. Returns None if not found."""
        with get_connection() as conn:
            contact_row = conn.execute(
                "SELECT * FROM contacts WHERE id = ?", (contact_id,)
            ).fetchone()

            if not contact_row:
                return None

            identities_rows = conn.execute(
                "SELECT * FROM contact_identities WHERE contact_id = ?", (contact_id,)
            ).fetchall()

            identities = [
                ContactIdentity(
                    id=row["id"],
                    contact_id=row["contact_id"],
                    platform=Platform(row["platform"]),
                    identity_type=row["identity_type"],
                    identity_value=row["identity_value"],
                    display_name=row["display_name"],
                    is_primary=bool(row["is_primary"]),
                    in_weaver=bool(row["in_weaver"]),
                )
                for row in identities_rows
            ]

            display_name = contact_row[
                "display_name"
            ] or self.display_name_resolver.resolve(contact_id)

            return ContactWithIdentities(
                id=contact_row["id"],
                display_name=display_name,
                is_me=bool(contact_row["is_me"]),
                has_photo=contact_row["photo_data"] is not None,
                message_count=contact_row["message_count"],
                first_message_at=contact_row["first_message_at"],
                last_message_at=contact_row["last_message_at"],
                identities=identities,
            )

    def list_contacts(
        self,
        search: Optional[str] = None,
        platforms: Sequence[Platform] = (),
        in_weaver: bool = False,
        has_messages: bool = False,
        unresolved: bool = False,
        has_suggested_match: bool = False,
        sort: str = "alphabetical",
        message_count_type: Optional[str] = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[ContactWithIdentities], int]:
        """List contacts with filtering and sorting.
        
        Args:
            platforms: Only contacts with an identity on any of these
            in_weaver: Also contacts that are in Weaver, or only those without platforms
            sort: Sorting mode - 'alphabetical', 'identity_count', 'message_count'
            message_count_type: When sort='message_count', which count to use:
                None/'both' = total message_count (default)
                'dm' = only DM conversation messages
                'group' = only group conversation messages
        
        Returns (contacts, total_count).
        """
        with get_connection() as conn:
            where_clauses = ["1=1"]
            params: list = []

            if search:
                where_clauses.append(
                    """(
                    c.display_name LIKE ? ESCAPE '\\' OR
                    EXISTS (
                        SELECT 1 FROM contact_identities ci 
                        WHERE ci.contact_id = c.id 
                        AND (ci.display_name LIKE ? ESCAPE '\\'
                             OR ci.identity_value LIKE ? ESCAPE '\\')
                    )
                )"""
                )
                escaped = (
                    search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                )
                search_pattern = f"%{escaped}%"
                params.extend([search_pattern, search_pattern, search_pattern])

            if platforms or in_weaver:
                where_clauses.append(
                    f"""EXISTS (
                    SELECT 1 FROM contact_identities ci 
                    WHERE ci.contact_id = c.id
                    AND (ci.platform IN ({",".join("?" * len(platforms))})
                         OR ci.in_weaver = {"1" if in_weaver else "NULL"})
                )"""
                )
                params.extend(platform.value for platform in platforms)

            if has_messages:
                where_clauses.append("c.message_count > 0")

            if unresolved:
                where_clauses.append("c.display_name IS NULL")

            if has_suggested_match:
                where_clauses.append(
                    """EXISTS (
                    SELECT 1 FROM suggested_matches sm
                    WHERE sm.status = 'pending'
                    AND (sm.contact_a_id = c.id OR sm.contact_b_id = c.id)
                )"""
                )

            where_sql = " AND ".join(where_clauses)

            # Get total count
            count_row = conn.execute(
                f"SELECT COUNT(*) as cnt FROM contacts c WHERE {where_sql}", params
            ).fetchone()
            total = count_row["cnt"]

            # Determine ORDER BY clause based on sort parameter
            # Always pin "Me" contact to top with is_me DESC
            # Use COALESCE to handle NULL values in message_count
            if sort == "identity_count":
                order_clause = """c.is_me DESC, 
                    (SELECT COUNT(*) FROM contact_identities ci WHERE ci.contact_id = c.id) DESC,
                    c.display_name COLLATE NOCASE ASC NULLS LAST"""
            elif sort == "message_count":
                if message_count_type in ("dm", "group"):
                    order_clause = f"""c.is_me DESC, 
                        (
                            SELECT COUNT(*)
                            FROM messages m
                            JOIN contact_identities ci ON m.sender_identity_id = ci.id
                            JOIN conversations conv ON m.conversation_id = conv.id
                            WHERE ci.contact_id = c.id
                            AND conv.is_group = {int(message_count_type == "group")}
                        ) DESC,
                        c.display_name COLLATE NOCASE ASC NULLS LAST"""
                else:
                    # Default: sort by total message_count
                    order_clause = "c.is_me DESC, COALESCE(c.message_count, 0) DESC, c.display_name COLLATE NOCASE ASC NULLS LAST"
            else:  # alphabetical (default)
                order_clause = "c.is_me DESC, c.display_name COLLATE NOCASE ASC NULLS LAST, c.last_message_at DESC NULLS LAST"

            # Get contacts
            contacts_rows = conn.execute(
                f"""SELECT * FROM contacts c 
                    WHERE {where_sql}
                    ORDER BY {order_clause}, c.id
                    LIMIT ? OFFSET ?""",
                params + [limit, offset],
            ).fetchall()

            # Batch load all identities for returned contacts in a single query
            contact_ids = [row["id"] for row in contacts_rows]
            identities_by_contact: dict[str, list] = {cid: [] for cid in contact_ids}
            
            if contact_ids:
                placeholders = ",".join("?" * len(contact_ids))
                all_identities = conn.execute(
                    f"SELECT * FROM contact_identities WHERE contact_id IN ({placeholders})",
                    contact_ids,
                ).fetchall()
                
                for i in all_identities:
                    identity = ContactIdentity(
                        id=i["id"],
                        contact_id=i["contact_id"],
                        platform=Platform(i["platform"]),
                        identity_type=i["identity_type"],
                        identity_value=i["identity_value"],
                        display_name=i["display_name"],
                        is_primary=bool(i["is_primary"]),
                        in_weaver=bool(i["in_weaver"]),
                    )
                    identities_by_contact[i["contact_id"]].append(identity)

            contacts = []
            for row in contacts_rows:
                display_name = row[
                    "display_name"
                ] or self.display_name_resolver.resolve(row["id"])

                contact = ContactWithIdentities(
                    id=row["id"],
                    display_name=display_name,
                    is_me=bool(row["is_me"]),
                    has_photo=row["photo_data"] is not None,
                    message_count=row["message_count"],
                    first_message_at=row["first_message_at"],
                    last_message_at=row["last_message_at"],
                    identities=identities_by_contact.get(row["id"], []),
                )
                contacts.append(contact)

            return contacts, total

    # WRITE OPERATIONS

    def update_display_name(self, contact_id: str, display_name: str) -> None:
        """
        Update contact display name. Marks as user-set to prevent vCard override.
        
        An empty name removes the name, so that the platforms' names show again.
        """
        display_name = display_name.strip() or None
        # Compute collapsed name for fuzzy matching
        collapsed_name = None
        if display_name:
            collapsed_name = self.normalizer.collapse_for_matching(display_name)
            if len(collapsed_name) < 4:
                collapsed_name = None
        
        with get_transaction() as conn:
            conn.execute(
                """UPDATE contacts 
                   SET display_name = ?, display_name_source = ?, collapsed_name = ?, updated_at = datetime('now') 
                   WHERE id = ?""",
                (display_name, "user" if display_name else None, collapsed_name, contact_id),
            )
        logger.info("Updated display name for contact %s (source: user)", contact_id)

    def update_photo(self, contact_id: str, photo_data: bytes) -> None:
        """Update contact photo. Marks as user-set to prevent vCard override."""
        with get_transaction() as conn:
            conn.execute(
                """UPDATE contacts 
                   SET photo_data = ?, photo_source = 'user', updated_at = datetime('now') 
                   WHERE id = ?""",
                (photo_data, contact_id),
            )
        logger.info("Updated photo for contact %s (source: user)", contact_id)

    def delete_photo(self, contact_id: str) -> None:
        """Delete contact photo."""
        with get_transaction() as conn:
            conn.execute(
                """UPDATE contacts 
                   SET photo_data = NULL, photo_source = NULL, updated_at = datetime('now') 
                   WHERE id = ?""",
                (contact_id,),
            )
        logger.info("Deleted photo for contact %s", contact_id)

    def merge_contacts(self, source_id: str, target_id: str) -> str:
        """Merge two contacts. Returns ID of merged contact (target_id)."""
        # Remove any pending suggestions involving source (it will be deleted)
        self._cleanup_suggestions_for_contact(source_id)
        
        merged_id = self.merger.merge(source_id, target_id)
        
        # Regenerate suggestions for merged contact (may have new matching identities)
        self.matcher.regenerate_suggestions_for_contact(merged_id)
        
        return merged_id
    
    def _cleanup_suggestions_for_contact(self, contact_id: str) -> int:
        """Remove pending suggestions involving a contact (used before deletion)."""
        with get_transaction() as conn:
            result = conn.execute(
                """DELETE FROM suggested_matches 
                   WHERE status = 'pending' 
                   AND (contact_a_id = ? OR contact_b_id = ?)""",
                (contact_id, contact_id),
            )
            removed = result.rowcount
        
        if removed > 0:
            logger.info("Removed %d pending suggestions for contact %s", removed, contact_id)
        
        return removed

    def unmerge_identity(
        self,
        contact_id: str,
        identity_id: str,
        new_display_name: Optional[str] = None,
    ) -> str:
        """Split identity into new contact. Returns ID of new contact."""
        return self.merger.unmerge(contact_id, identity_id, new_display_name)

    # SUGGESTED MATCHES

    def get_suggested_matches(self, limit: int = 50) -> list[dict]:
        """
        Get pending suggested matches with contact details.

        Pairs where both contacts have messages come first, then pairs where one
        does, then the rest. Within each, the most likely match comes first.
        """
        with get_connection() as conn:
            rows = conn.execute(
                """SELECT sm.* FROM suggested_matches sm
                   JOIN contacts a ON a.id = sm.contact_a_id
                   JOIN contacts b ON b.id = sm.contact_b_id
                   WHERE sm.status = 'pending'
                   ORDER BY (a.message_count > 0) + (b.message_count > 0) DESC,
                            sm.confidence DESC
                   LIMIT ?""",
                (limit,),
            ).fetchall()

        suggestions = []
        for row in rows:
            contact_a = self.get_contact(row["contact_a_id"])
            contact_b = self.get_contact(row["contact_b_id"])

            if contact_a and contact_b:
                suggestions.append(
                    {
                        "id": row["id"],
                        "contact_a": contact_a.model_dump(),
                        "contact_b": contact_b.model_dump(),
                        "confidence": row["confidence"],
                        "reason": row["reason"],
                    }
                )

        return suggestions

    def generate_suggested_matches(self) -> dict:
        """Generate and save new suggested matches.
        
        Clears all pending suggestions before regenerating to ensure a fresh set.
        
        Returns:
            Dict with 'cleared' and 'created' counts.
        """
        # Clear existing pending suggestions first
        with get_transaction() as conn:
            result = conn.execute(
                "DELETE FROM suggested_matches WHERE status = 'pending'"
            )
            cleared = result.rowcount
            if cleared > 0:
                logger.info("Cleared %d pending suggested matches", cleared)
        
        # Use a high limit to capture diverse matches (including lower-confidence patterns)
        # This ensures contact-specific suggestions show relevant matches
        suggestions = self.matcher.generate_suggestions(limit=2000)
        created = self.matcher.save_suggestions(suggestions)
        
        return {"cleared": cleared, "created": created}

    def accept_suggested_match(self, suggestion_id: str) -> str:
        """Accept suggested match (merge contacts). Returns ID of merged contact."""
        from viewer.contacts.merger import MERGE_TYPE_SUGGESTION, TRIGGERED_BY_USER
        
        with get_connection() as conn:
            suggestion = conn.execute(
                "SELECT * FROM suggested_matches WHERE id = ?", (suggestion_id,)
            ).fetchone()

            if not suggestion:
                raise ValueError(f"Suggestion not found: {suggestion_id}")

            if suggestion["status"] != "pending":
                raise ValueError(f"Suggestion already resolved: {suggestion['status']}")

        # Remove pending suggestions for source contact (will be deleted during merge)
        source_id = suggestion["contact_a_id"]
        self._cleanup_suggestions_for_contact(source_id)

        merged_id = self.merger.merge(
            suggestion["contact_a_id"], 
            suggestion["contact_b_id"],
            merge_type=MERGE_TYPE_SUGGESTION,
            reason=suggestion["reason"],  # sqlite3.Row uses bracket access
            triggered_by=TRIGGERED_BY_USER,
        )

        logger.info("Accepted suggestion %s, merged to %s", suggestion_id, merged_id)
        
        # Regenerate suggestions for merged contact (may have new matching identities)
        self.matcher.regenerate_suggestions_for_contact(merged_id)
        
        return merged_id

    def reject_suggested_match(self, suggestion_id: str) -> None:
        """Reject suggested match."""
        with get_transaction() as conn:
            result = conn.execute(
                """UPDATE suggested_matches 
                   SET status = 'rejected', resolved_at = datetime('now')
                   WHERE id = ? AND status = 'pending'""",
                (suggestion_id,),
            )
            if result.rowcount == 0:
                raise ValueError(
                    f"Suggestion not found or already resolved: {suggestion_id}"
                )

        logger.info("Rejected suggestion %s", suggestion_id)

    # ME CONTACT MANAGEMENT

    def set_as_me(self, contact_id: str) -> str:
        """
        Designate a contact as "Me".
        
        - Sets is_me=TRUE on the target contact
        - If an existing "Me" contact exists, merges its identities into this contact
        - Returns the contact_id (unchanged)
        
        Args:
            contact_id: ID of the contact to designate as "Me"
            
        Returns:
            The contact_id
            
        Raises:
            ValueError: If contact not found or already is "Me"
        """
        from viewer.contacts.merger import MERGE_TYPE_MANUAL, TRIGGERED_BY_USER
        
        # Verify contact exists
        contact = self.get_contact(contact_id)
        if not contact:
            raise ValueError(f"Contact not found: {contact_id}")
        
        if contact.is_me:
            raise ValueError("Contact is already designated as Me")
        
        with get_transaction() as conn:
            old_me = conn.execute(
                "SELECT id FROM contacts WHERE is_me = TRUE"
            ).fetchone()
            conn.execute(
                """UPDATE contacts 
                   SET is_me = TRUE, updated_at = datetime('now') 
                   WHERE id = ?""",
                (contact_id,),
            )
            if not old_me:
                relink_contacts(conn, contact_id)
        
        if old_me:
            try:
                self.merger.merge(
                    old_me["id"], 
                    contact_id,
                    merge_type=MERGE_TYPE_MANUAL,
                    reason="Set as Me - merged old Me contact",
                    triggered_by=TRIGGERED_BY_USER,
                )
            except Exception:
                # Do not leave two "Me" contacts behind
                with get_transaction() as conn:
                    conn.execute(
                        "UPDATE contacts SET is_me = FALSE WHERE id = ?", (contact_id,)
                    )
                raise
        
        logger.info("Set contact %s as Me", contact_id)
        return contact_id

    def claim_identity_as_me(self, identity_id: str) -> str:
        """
        Move an identity to the "Me" contact, creating that contact if needed.
        
        Deletes the identity's old contact if nothing is left of it.
        
        Returns:
            ID of the "Me" contact
            
        Raises:
            LookupError: If the identity does not exist
            ValueError: If the identity already belongs to "Me"
        """
        with get_transaction() as conn:
            owner = conn.execute(
                """SELECT c.id, c.is_me FROM contact_identities ci
                   JOIN contacts c ON c.id = ci.contact_id
                   WHERE ci.id = ?""",
                (identity_id,),
            ).fetchone()
            if not owner:
                raise LookupError(f"Identity {identity_id} not found")
            if owner["is_me"]:
                raise ValueError("This identity already belongs to Me")
            
            me = conn.execute("SELECT id FROM contacts WHERE is_me = TRUE").fetchone()
            if me:
                me_id = me["id"]
            else:
                me_id = str(uuid4())
                conn.execute(
                    "INSERT INTO contacts (id, display_name, is_me) VALUES (?, 'Me', TRUE)",
                    (me_id,),
                )
            
            conn.execute(
                "UPDATE contact_identities SET contact_id = ? WHERE id = ?",
                (me_id, identity_id),
            )
            relink_contacts(conn, me_id, owner["id"])
            
            remaining = conn.execute(
                "SELECT COUNT(*) FROM contact_identities WHERE contact_id = ?",
                (owner["id"],),
            ).fetchone()[0]
            if remaining == 0:
                conn.execute(
                    "UPDATE conversations SET contact_id = NULL WHERE contact_id = ?",
                    (owner["id"],),
                )
                conn.execute("DELETE FROM contacts WHERE id = ?", (owner["id"],))
        
        self.stats.recalculate(me_id)
        if remaining:
            self.stats.recalculate(owner["id"])
        return me_id


# Singleton instance
_contact_service: Optional[ContactService] = None


def get_contact_service() -> ContactService:
    """Get global contact service instance."""
    global _contact_service
    if _contact_service is None:
        _contact_service = ContactService()
    return _contact_service
