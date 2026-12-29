"""Identity resolution - convert raw identifiers to ContactIdentity records."""

import json
import logging
from typing import Optional
from uuid import uuid4

from viewer.db import get_connection, Contact, ContactIdentity
from viewer.db.enums import Platform, IdentityType
from viewer.contacts.normalizer import get_normalizer, IdentityNormalizer
from viewer.contacts.merger import (
    MERGE_TYPE_AUTO_PHONE,
    MERGE_TYPE_AUTO_EMAIL,
    MERGE_TYPE_AUTO_NAME,
    TRIGGERED_BY_IMPORT,
)
from viewer.processors.types import MeIdentity

logger = logging.getLogger(__name__)


class IdentityResolver:
    """
    Resolves raw identifiers (phone, email, username) to ContactIdentity records.
    
    Handles:
    - Creating new contacts and identities as needed
    - Auto-merging contacts with same phone/email
    - Tracking "me" identities
    
    Uses the shared IdentityNormalizer from contacts package for consistent
    normalization across the system (including Gmail variant handling).
    
    Note on display name matching:
    - For platforms like Instagram where the export uses display names (not unique
      usernames), we do NOT use display name matching to merge contacts
    - This is because multiple different users can have the same display name
    - Users can manually merge contacts if they know they're the same person
    """
    
    # Platforms where display name matching should NOT be used for auto-merge
    # These platforms use display names in exports, which are not unique identifiers
    PLATFORMS_WITHOUT_UNIQUE_IDENTIFIERS = {Platform.INSTAGRAM}
    
    def __init__(self):
        # Cache for performance: (platform, identifier) -> identity_id
        self._identity_cache: dict[tuple[Platform, str], str] = {}
        self._cache_loaded: bool = False
        self._me_contact_id: Optional[str] = None
        self._me_identities: set[tuple[Platform, str]] = set()
        self._me_display_name: Optional[str] = None  # Track display name for "Me" contact
        self._linked_to_me: set[str] = set()  # Identities known to belong to "Me"
        self._merged_contacts: set[str] = set()  # Track merged contacts to avoid repeated merges
        self._normalizer: IdentityNormalizer = get_normalizer()
    
    def load_cache(self) -> None:
        """Pre-load all existing identities into cache for fast lookups."""
        if self._cache_loaded:
            return
        
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT platform, identity_value, id FROM contact_identities"
            ).fetchall()
            
            for row in rows:
                cache_key = (Platform(row['platform']), row['identity_value'])
                self._identity_cache[cache_key] = row['id']
        
        self._cache_loaded = True
        logger.info(f"Loaded identity cache: {len(self._identity_cache)} identities")
    
    def register_me_identity(self, me: MeIdentity) -> None:
        """
        Register an identity as belonging to "me".
        
        Also registers the display_name as an alias for "me" if provided and
        it's a meaningful display name (not just "Me" or similar generic values).
        This is important for platforms like Instagram where the export folder
        contains the username but messages use the display name.
        
        Args:
            me: MeIdentity from export metadata
        """
        normalized, _ = self._normalize(me.platform, me.identifier)
        key = (me.platform, normalized)
        self._me_identities.add(key)
        logger.debug(f"Registered me identity: {me.platform.value}:{normalized}")
        
        # Also register display name as a "me" identity if:
        # 1. Display name is provided
        # 2. It's different from the identifier
        # 3. It's not a generic value like "Me" that shouldn't be used for matching
        if me.display_name:
            display_normalized, _ = self._normalize(me.platform, me.display_name)
            
            # Skip generic display names that shouldn't be used as identifiers
            # These are common placeholders that could match other users
            generic_names = {"me", "myself", "i", "user"}
            
            if (
                display_normalized != normalized
                and display_normalized not in generic_names
            ):
                display_key = (me.platform, display_normalized)
                self._me_identities.add(display_key)
                logger.debug(
                    f"Registered me display name alias: "
                    f"{me.platform.value}:{display_normalized}"
                )
            
            # Store display name for UI purposes (use first non-None display name)
            if not self._me_display_name:
                self._me_display_name = me.display_name
                logger.debug(f"Set me display name: {me.display_name}")
    
    def normalize(self, platform: Platform, identifier: str) -> str:
        """Return an identifier the way contact_identities has it."""
        return self._normalize(platform, identifier)[0]

    def is_me(self, platform: Platform, normalized: str) -> bool:
        """Whether an export named the owner like this."""
        return (platform, normalized) in self._me_identities

    def _normalize(
        self, platform: Platform, identifier: str
    ) -> tuple[str, IdentityType]:
        """Normalize an identifier, which some platforms only have one kind of."""
        # A username made of digits is not a phone number
        username_only = platform in (
            Platform.INSTAGRAM, Platform.SNAPCHAT, Platform.DISCORD
        )
        return self._normalizer.normalize(
            identifier, IdentityType.USERNAME if username_only else None
        )

    def resolve(
        self,
        platform: Platform,
        identifier: str,
        display_name: Optional[str] = None,
        contact_id: Optional[str] = None,
    ) -> str:
        """
        Resolve a raw identifier to a ContactIdentity ID.
        
        Creates contact and identity if they don't exist.
        Auto-merges if a definitive match is found.
        
        Args:
            platform: The platform this identifier is from
            identifier: Raw identifier (phone, email, username)
            display_name: Optional display name from the platform
            contact_id: Contact that a new identity belongs to, if it is known
            
        Returns:
            ContactIdentity ID
        """
        # Use shared normalizer
        normalized, identity_type = self._normalize(platform, identifier)
        cache_key = (platform, normalized)
        
        # Check if this is a "me" identity
        is_me = cache_key in self._me_identities
        
        # Check cache (but still need to verify "me" linkage)
        if cache_key in self._identity_cache:
            identity_id = self._identity_cache[cache_key]
            # Even with cache hit, ensure "me" identities are linked correctly
            # (identity may have been cached before being registered as "me")
            if is_me:
                self._ensure_linked_to_me(identity_id)
            return identity_id
        
        # Look up existing identity in database
        identity_id = self._find_identity(platform, normalized)
        
        if identity_id:
            # If this is a "me" identity, ensure it's linked to the "Me" contact
            if is_me:
                self._ensure_linked_to_me(identity_id)
            self._identity_cache[cache_key] = identity_id
            return identity_id
        
        # If this is a "me" identity, always use the "Me" contact
        # This must be checked BEFORE name matching to prevent linking "me" 
        # identities to other contacts with the same display name
        if is_me:
            contact_id = self._get_or_create_me_contact()
        elif contact_id is None:
            # Check for definitive match (same phone/email on different platform)
            contact_id = self._find_definitive_match(normalized, identity_type)
            
            # Only use display name matching for platforms with unique identifiers
            # For platforms like Instagram where exports use display names (not unique
            # usernames), we skip name matching to avoid merging different people
            # who happen to have the same display name
            use_name_matching = platform not in self.PLATFORMS_WITHOUT_UNIQUE_IDENTIFIERS
            
            if not use_name_matching:
                logger.debug(
                    f"Skipping name matching for {platform.value}:{normalized} "
                    f"(platform uses non-unique display names)"
                )
            
            # Also check for exact name match (same display_name)
            if contact_id is None and display_name and use_name_matching:
                contact_id = self._find_exact_name_match(display_name)
            
            # Check for collapsed name match (e.g., 'maxwinter' == 'Max Winter')
            # This matches usernames to display names when spaces/underscores are removed
            if contact_id is None and use_name_matching:
                contact_id = self._find_collapsed_name_match(normalized, display_name)
            
            if contact_id is None:
                # Create new contact
                contact_id = self._create_contact(display_name)
        
        # Create the identity
        identity_id = self._create_identity(
            contact_id=contact_id,
            platform=platform,
            identity_type=identity_type,
            identity_value=normalized,
            display_name=display_name,
        )
        
        self._identity_cache[cache_key] = identity_id
        return identity_id
    
    def _find_identity(self, platform: Platform, normalized: str) -> Optional[str]:
        """
        Find existing identity by platform and normalized value.
        
        Args:
            platform: Platform to search
            normalized: Normalized identifier value
            
        Returns:
            Identity ID if found, None otherwise
        """
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id FROM contact_identities 
                WHERE platform = ? AND identity_value = ?
                """,
                (platform.value, normalized)
            ).fetchone()
            return row['id'] if row else None
    
    def _find_definitive_match(
        self, 
        normalized: str, 
        identity_type: IdentityType
    ) -> Optional[str]:
        """
        Find a contact with the same phone or email on any platform.
        
        This enables auto-merging across platforms.
        
        Args:
            normalized: Normalized identifier value
            identity_type: Type of identifier
            
        Returns:
            Contact ID if match found, None otherwise
        """
        if identity_type not in (IdentityType.PHONE, IdentityType.EMAIL):
            # Only phone and email are definitive
            return None
        
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT contact_id FROM contact_identities 
                WHERE identity_type = ? AND identity_value = ?
                LIMIT 1
                """,
                (identity_type.value, normalized)
            ).fetchone()
            return row['contact_id'] if row else None
    
    def _find_exact_name_match(self, display_name: str) -> Optional[str]:
        """
        Find a contact with the exact same display name.
        
        This enables auto-merging contacts with identical names.
        
        Args:
            display_name: Display name to match (case-insensitive)
            
        Returns:
            Contact ID if match found, None otherwise
        """
        if not display_name or not display_name.strip():
            return None
        
        # Normalize the name for comparison (lowercase, trimmed)
        normalized_name = display_name.strip().lower()
        
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id FROM contacts 
                WHERE LOWER(TRIM(display_name)) = ?
                AND is_me = FALSE
                LIMIT 1
                """,
                (normalized_name,)
            ).fetchone()
            
            if row:
                logger.debug(f"Found exact name match for '{display_name}' -> contact {row['id']}")
            
            return row['id'] if row else None
    
    def _find_collapsed_name_match(
        self, 
        normalized_identifier: str, 
        display_name: Optional[str]
    ) -> Optional[str]:
        """
        Find a contact where the collapsed identifier matches a collapsed display name.
        
        This enables auto-merging contacts where:
        - Username 'maxwinter' matches display name 'Max Winter'
        - Username 'nora_fields' matches display name 'Nora Fields'
        
        Collapse = remove all non-alphanumeric chars, lowercase.
        Uses indexed collapsed_name column for O(1) lookup.
        
        Args:
            normalized_identifier: The normalized identifier (e.g., username)
            display_name: Optional display name being added
            
        Returns:
            Contact ID if match found, None otherwise
        """
        # Collapse the identifier for matching
        collapsed_identifier = self._normalizer.collapse_for_matching(normalized_identifier)
        
        # Don't match very short collapsed names (too many false positives)
        if len(collapsed_identifier) < 4:
            return None
        
        with get_connection() as conn:
            # Direct indexed lookup instead of fetching all contacts
            row = conn.execute(
                """SELECT id FROM contacts 
                   WHERE collapsed_name = ? AND is_me = FALSE
                   LIMIT 1""",
                (collapsed_identifier,)
            ).fetchone()
            
            if row:
                logger.info(
                    f"Found collapsed name match: '{normalized_identifier}' "
                    f"(collapsed: '{collapsed_identifier}') -> contact {row['id']}"
                )
                return row['id']
            
            # Also check if display_name matches existing contact's collapsed_name
            if display_name:
                collapsed_display = self._normalizer.collapse_for_matching(display_name)
                if len(collapsed_display) >= 4:
                    row = conn.execute(
                        """SELECT id FROM contacts
                           WHERE collapsed_name = ?
                           AND is_me = FALSE
                           LIMIT 1""",
                        (collapsed_display,)
                    ).fetchone()
                    if row:
                        logger.info(
                            f"Found collapsed name match: '{display_name}' "
                            f"(collapsed: '{collapsed_display}') -> contact {row['id']}"
                        )
                        return row['id']
        
        return None
    
    def _get_or_create_me_contact(self) -> str:
        """
        Get or create the "Me" contact.
        
        Uses the display name from registered me identities if available,
        formatted as "{Name} (Me)".
        
        Returns:
            Contact ID for "Me"
        """
        if self._me_contact_id:
            return self._me_contact_id
        
        # Determine display name: use "{Name} (Me)" if we have a name, else just "Me"
        display_name = f"{self._me_display_name} (Me)" if self._me_display_name else "Me"
        
        with get_connection() as conn:
            row = conn.execute(
                "SELECT id, display_name FROM contacts WHERE is_me = TRUE"
            ).fetchone()
            
            if row:
                self._me_contact_id = row['id']
                # Update display name if we have a better one and current is just "Me"
                if self._me_display_name and row['display_name'] == "Me":
                    conn.execute(
                        """
                        UPDATE contacts SET display_name = ?, updated_at = datetime('now')
                        WHERE id = ?
                        """,
                        (display_name, self._me_contact_id)
                    )
                    conn.commit()
                    logger.info(f"Updated Me contact display name to: {display_name}")
            else:
                # Create "Me" contact (no collapsed_name needed - excluded from matching)
                contact = Contact(display_name=display_name, is_me=True)
                conn.execute(
                    """
                    INSERT INTO contacts (id, display_name, display_name_source, is_me, collapsed_name, created_at, updated_at)
                    VALUES (?, ?, 'import', TRUE, NULL, datetime('now'), datetime('now'))
                    """,
                    (contact.id, contact.display_name)
                )
                conn.commit()
                self._me_contact_id = contact.id
                logger.info(f"Created Me contact with display name: {display_name}")
            
            return self._me_contact_id
    
    def _ensure_linked_to_me(self, identity_id: str) -> None:
        """
        Ensure an existing identity is linked to the "Me" contact.
        
        If the identity is linked to a different contact, merge that contact
        into "Me" (moving all its identities to "Me" contact).
        
        Args:
            identity_id: The ID of the identity to check/update
        """
        if identity_id in self._linked_to_me:
            return
        
        me_contact_id = self._get_or_create_me_contact()
        
        with get_connection() as conn:
            # Check current contact_id and get contact details for snapshot
            row = conn.execute(
                """SELECT ci.contact_id, ci.identity_value, ci.identity_type,
                          c.display_name, c.message_count, c.first_message_at, c.last_message_at
                   FROM contact_identities ci
                   JOIN contacts c ON c.id = ci.contact_id
                   WHERE ci.id = ?""",
                (identity_id,)
            ).fetchone()
            
            if not row:
                logger.warning(f"Identity {identity_id} not found in _ensure_linked_to_me")
                return
            
            old_contact_id = row['contact_id']
            
            # Skip if already linked to Me or already merged
            if old_contact_id == me_contact_id:
                self._linked_to_me.add(identity_id)
                return
            if old_contact_id in self._merged_contacts:
                return
            
            # Create snapshot of the old contact before merge
            old_identities = conn.execute(
                """SELECT platform, identity_type, identity_value, display_name 
                   FROM contact_identities WHERE contact_id = ?""",
                (old_contact_id,)
            ).fetchall()
            
            source_snapshot = {
                "id": old_contact_id,
                "display_name": row['display_name'],
                "message_count": row['message_count'],
                "first_message_at": row['first_message_at'],
                "last_message_at": row['last_message_at'],
                "identities": [
                    {
                        "platform": i['platform'],
                        "identity_type": i['identity_type'],
                        "identity_value": i['identity_value'],
                        "display_name": i['display_name'],
                    }
                    for i in old_identities
                ]
            }
            
            # Determine merge type based on identity type
            if row['identity_type'] == IdentityType.PHONE.value:
                merge_type = MERGE_TYPE_AUTO_PHONE
            elif row['identity_type'] == IdentityType.EMAIL.value:
                merge_type = MERGE_TYPE_AUTO_EMAIL
            else:
                merge_type = MERGE_TYPE_AUTO_NAME
            
            # Record the merge in history
            merge_history_id = str(uuid4())
            conn.execute(
                """INSERT INTO merge_history 
                   (id, source_contact_id, target_contact_id, merge_type, reason, source_snapshot, triggered_by, merged_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
                (
                    merge_history_id, 
                    old_contact_id, 
                    me_contact_id, 
                    merge_type,
                    f"Me identity discovered: {row['identity_value']}",
                    json.dumps(source_snapshot),
                    TRIGGERED_BY_IMPORT,
                )
            )
            
            # Merge the old contact into "Me" contact
            # Move ALL identities from the old contact to "Me"
            logger.info(f"Merging contact {old_contact_id} into Me contact (triggered by {row['identity_value']})")
            
            cursor = conn.execute(
                """
                UPDATE contact_identities 
                SET contact_id = ?
                WHERE contact_id = ?
                """,
                (me_contact_id, old_contact_id)
            )
            logger.info(f"Updated {cursor.rowcount} identities")
            
            # Its DMs are not conversations with "Me": the end of the import
            # links them to whoever is on the other side
            conn.execute(
                "UPDATE conversations SET contact_id = NULL WHERE contact_id = ?",
                (old_contact_id,)
            )
            
            # Delete the now-orphaned contact
            cursor = conn.execute(
                "DELETE FROM contacts WHERE id = ?",
                (old_contact_id,)
            )
            logger.info(f"Deleted {cursor.rowcount} contacts")
            
            conn.commit()
            
            # Track that we've merged this contact so we don't try again
            self._merged_contacts.add(old_contact_id)
            self._linked_to_me.add(identity_id)
    
    def _create_contact(self, display_name: Optional[str]) -> str:
        """
        Create a new contact.
        
        Args:
            display_name: Optional display name
            
        Returns:
            New contact ID
        """
        contact = Contact(display_name=display_name)
        
        # Compute collapsed name for fuzzy matching index
        collapsed_name = None
        if display_name:
            collapsed_name = self._normalizer.collapse_for_matching(display_name)
            if len(collapsed_name) < 4:
                collapsed_name = None  # Too short to be useful for matching
        
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO contacts (id, display_name, display_name_source, collapsed_name, created_at, updated_at)
                VALUES (?, ?, 'import', ?, datetime('now'), datetime('now'))
                """,
                (contact.id, contact.display_name, collapsed_name)
            )
            conn.commit()
        
        return contact.id
    
    def _create_identity(
        self,
        contact_id: str,
        platform: Platform,
        identity_type: IdentityType,
        identity_value: str,
        display_name: Optional[str],
    ) -> str:
        """
        Create a new contact identity.
        
        Args:
            contact_id: Contact this identity belongs to
            platform: Platform for this identity
            identity_type: Type of identifier
            identity_value: Normalized identifier value
            display_name: Optional display name
            
        Returns:
            New identity ID
        """
        identity = ContactIdentity(
            contact_id=contact_id,
            platform=platform,
            identity_type=identity_type,
            identity_value=identity_value,
            display_name=display_name,
        )
        
        try:
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO contact_identities 
                    (id, contact_id, platform, identity_type, identity_value, display_name, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
                    """,
                    (
                        identity.id,
                        identity.contact_id,
                        identity.platform.value,
                        identity.identity_type.value,
                        identity.identity_value,
                        identity.display_name,
                    )
                )
                conn.commit()
                logger.debug(
                    f"Created identity: {platform.value}:{identity_value} -> contact {contact_id}"
                )
        except Exception as e:
            logger.error(
                f"Failed to create identity: {e} | "
                f"id={identity.id}, contact_id={contact_id}, platform={platform.value}, "
                f"type={identity_type.value}, value={identity_value!r}"
            )
            raise
        
        return identity.id
    
    def clear_cache(self) -> None:
        """Clear the identity and merge tracking caches."""
        self._identity_cache.clear()
        self._cache_loaded = False
        self._merged_contacts.clear()
        self._linked_to_me.clear()
        self._me_contact_id = None
        self._me_identities.clear()
        self._me_display_name = None
