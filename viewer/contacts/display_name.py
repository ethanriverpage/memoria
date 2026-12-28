"""Contact display name resolution logic."""

import re

from viewer.db import get_connection
from viewer.db.enums import IdentityType


class DisplayNameResolver:
    """
    Resolves the best display name for a contact.
    
    Priority order:
    1. User-set display name (Contact.display_name if not null)
    2. Platform display name in "First Last" format
    3. Most recent platform display name
    4. Best identity value (email > formatted phone > username)
    """
    
    # Regex for "First Last" format names
    # Matches names like "John Smith", "Mary Jane", etc.
    FIRST_LAST_PATTERN = re.compile(r'^[A-Z][a-z]+ [A-Z][a-z]+$')
    
    def resolve(self, contact_id: str) -> str:
        """
        Get the best display name for a contact.
        
        Args:
            contact_id: Contact to resolve name for
            
        Returns:
            Best available display name
        """
        with get_connection() as conn:
            # Get contact and identities
            contact = conn.execute(
                "SELECT display_name, is_me FROM contacts WHERE id = ?",
                (contact_id,)
            ).fetchone()
            
            if not contact:
                return "Unknown"
            
            # Priority 1: User-set name
            if contact['display_name']:
                return contact['display_name']
            
            # Special case: "Me" contact
            if contact['is_me']:
                return "Me"
            
            # Get all identities for this contact
            identities = conn.execute(
                """SELECT platform, identity_type, identity_value, display_name, created_at
                   FROM contact_identities 
                   WHERE contact_id = ?
                   ORDER BY created_at DESC""",
                (contact_id,)
            ).fetchall()
            
            if not identities:
                return "Unknown"
            
            # Priority 2: "First Last" format platform name
            for ident in identities:
                if ident['display_name'] and self._is_first_last_format(ident['display_name']):
                    return ident['display_name']
            
            # Priority 3: Any platform display name
            for ident in identities:
                if ident['display_name']:
                    return ident['display_name']
            
            # Priority 4: Best identity value
            return self._best_identity_value(identities)
    
    def _is_first_last_format(self, name: str) -> bool:
        """
        Check if name matches "First Last" format.
        
        Args:
            name: Name to check
            
        Returns:
            True if name appears to be a real name in First Last format
        """
        if not name:
            return False
        return bool(self.FIRST_LAST_PATTERN.match(name))
    
    def _best_identity_value(self, identities: list) -> str:
        """
        Get best identity value as display name.
        
        Priority: email > formatted phone > username
        
        Args:
            identities: List of identity rows
            
        Returns:
            Best identity value formatted for display
        """
        # Try email first
        for ident in identities:
            if ident['identity_type'] == IdentityType.EMAIL.value:
                return ident['identity_value']
        
        # Then phone (format nicely)
        for ident in identities:
            if ident['identity_type'] == IdentityType.PHONE.value:
                return self._format_phone(ident['identity_value'])
        
        # Finally username
        for ident in identities:
            if ident['identity_type'] == IdentityType.USERNAME.value:
                return f"@{ident['identity_value']}"
        
        # Fallback
        return identities[0]['identity_value'] if identities else "Unknown"
    
    def _format_phone(self, phone: str) -> str:
        """
        Format E.164 phone for display.
        
        Args:
            phone: Phone in E.164 format (e.g., +14045551234)
            
        Returns:
            Formatted phone (e.g., +1 (404) 555-1234)
        """
        if not phone.startswith('+'):
            return phone
        
        # US number: +14045551234 -> +1 (404) 555-1234
        if phone.startswith('+1') and len(phone) == 12:
            return f"+1 ({phone[2:5]}) {phone[5:8]}-{phone[8:]}"
        
        # Other: just add spaces for readability
        return phone

