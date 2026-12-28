"""Identity normalization utilities."""

import re
import unicodedata
from typing import Optional

import phonenumbers
from phonenumbers import NumberParseException

from viewer.db.enums import IdentityType


def _strip_invisible_chars(text: str) -> str:
    """
    Remove invisible Unicode characters from text.
    
    This removes characters in Unicode categories:
    - Cf: Format characters (e.g., U+200E LEFT-TO-RIGHT MARK, U+200F RIGHT-TO-LEFT MARK)
    - Cc: Control characters
    
    These characters can appear in data exports (e.g., Instagram) due to bidirectional
    text handling and cause identical-looking strings to be treated as different.
    
    Args:
        text: Input string that may contain invisible characters
        
    Returns:
        String with invisible characters removed
    """
    return ''.join(
        c for c in text
        if unicodedata.category(c) not in ('Cf', 'Cc')
    )


class IdentityNormalizer:
    """
    Normalizes identifiers to canonical form for matching.
    
    Normalization rules:
    - Phone: E.164 format (+14045551234)
    - Email: lowercase, trim whitespace, handle gmail variants
    - Username: lowercase, strip @ prefix
    """
    
    # Gmail/Googlemail are equivalent
    GMAIL_DOMAINS = {'gmail.com', 'googlemail.com'}
    
    def normalize(
        self, 
        identifier: str, 
        identity_type: Optional[IdentityType] = None
    ) -> tuple[str, IdentityType]:
        """
        Normalize an identifier and determine its type.
        
        Args:
            identifier: Raw identifier string
            identity_type: If known, the type; otherwise auto-detect
            
        Returns:
            Tuple of (normalized_value, identity_type)
        """
        identifier = identifier.strip()
        
        # Auto-detect type if not provided
        if identity_type is None:
            identity_type = self._detect_type(identifier)
        
        if identity_type == IdentityType.PHONE:
            return self._normalize_phone(identifier), IdentityType.PHONE
        elif identity_type == IdentityType.EMAIL:
            return self._normalize_email(identifier), IdentityType.EMAIL
        else:
            return self._normalize_username(identifier), IdentityType.USERNAME
    
    def _detect_type(self, identifier: str) -> IdentityType:
        """Auto-detect identity type from format."""
        # Phone: starts with + or contains mostly digits
        cleaned = re.sub(r'[\s\-\(\)\.]', '', identifier)
        if re.fullmatch(r'\+\d+|\d{7,}', cleaned):
            return IdentityType.PHONE
        
        # Email: contains @ with domain
        if '@' in identifier and '.' in identifier.split('@')[-1]:
            return IdentityType.EMAIL
        
        # Default to username
        return IdentityType.USERNAME
    
    # Default region for phone number parsing when no country code provided
    DEFAULT_REGION = "US"
    
    def _normalize_phone(self, phone: str) -> str:
        """
        Normalize phone to E.164 format using the phonenumbers library.
        
        Examples:
            (404) 555-1234 -> +14045551234
            404-555-1234 -> +14045551234
            +1 404 555 1234 -> +14045551234
            +44 20 7946 0958 -> +442079460958
        """
        try:
            # Parse the phone number, using default region if no country code
            parsed = phonenumbers.parse(phone, self.DEFAULT_REGION)
            
            # Check if it's a valid number
            if phonenumbers.is_valid_number(parsed):
                # Format to E.164 (e.g., +14045551234)
                return phonenumbers.format_number(
                    parsed, phonenumbers.PhoneNumberFormat.E164
                )
            
            # If not valid, try to format it anyway for consistency
            return phonenumbers.format_number(
                parsed, phonenumbers.PhoneNumberFormat.E164
            )
            
        except NumberParseException:
            # Fall back to manual normalization if parsing fails
            return self._normalize_phone_fallback(phone)
    
    def _normalize_phone_fallback(self, phone: str) -> str:
        """
        Fallback phone normalization when phonenumbers library fails.
        
        Used for edge cases or malformed numbers.
        """
        # Remove all non-digit characters except leading +
        if phone.startswith('+'):
            cleaned = '+' + re.sub(r'\D', '', phone[1:])
        else:
            cleaned = re.sub(r'\D', '', phone)
        
        # Add country code if missing (assume US for 10 digits)
        if not cleaned.startswith('+'):
            if len(cleaned) == 10:
                cleaned = '+1' + cleaned
            elif len(cleaned) == 11 and cleaned.startswith('1'):
                cleaned = '+' + cleaned
            else:
                # Unknown format, add + prefix
                cleaned = '+' + cleaned
        
        return cleaned
    
    def _normalize_email(self, email: str) -> str:
        """
        Normalize email address.
        
        - Lowercase
        - Trim whitespace
        - Normalize gmail/googlemail variants
        - Remove dots and +suffix for gmail
        """
        email = email.lower().strip()
        
        # Normalize gmail variants
        parts = email.split('@')
        if len(parts) == 2:
            local, domain = parts
            if domain in self.GMAIL_DOMAINS:
                # Remove dots from local part (gmail ignores them)
                # Remove +suffix (gmail ignores everything after +)
                local = local.split('+')[0].replace('.', '')
                return f"{local}@gmail.com"
        
        return email
    
    def _normalize_username(self, username: str) -> str:
        """
        Normalize username: strip invisible chars, lowercase, strip @ prefix.
        
        Invisible characters (U+200E LEFT-TO-RIGHT MARK, etc.) can appear in
        data exports due to bidirectional text handling and cause identical-
        looking names to be treated as different identities.
        """
        username = _strip_invisible_chars(username)
        return username.lower().strip().lstrip('@')
    
    def normalize_for_comparison(self, value: str) -> str:
        """
        Normalize a string for comparison purposes.
        
        - Strip invisible Unicode characters
        - Lowercase
        - Strip leading/trailing whitespace
        - Collapse internal whitespace to single spaces
        
        Args:
            value: String to normalize
            
        Returns:
            Normalized string for comparison
        """
        if not value:
            return ""
        value = _strip_invisible_chars(value)
        return " ".join(value.lower().split())
    
    def collapse_for_matching(self, value: str) -> str:
        """
        Collapse a string for fuzzy name matching.
        
        This is used to match usernames like 'maxwinter' with display names 
        like 'Max Winter' or 'max_winter'.
        
        - Lowercase
        - Remove ALL whitespace, underscores, hyphens, dots, and special chars
        - Keep only alphanumeric characters
        
        Args:
            value: String to collapse (username or display name)
            
        Returns:
            Collapsed string containing only lowercase alphanumeric chars
        """
        if not value:
            return ""
        # Keep only alphanumeric, convert to lowercase
        return re.sub(r'[^a-z0-9]', '', value.lower())
    
    def are_equivalent(
        self, 
        id1: str, 
        id2: str, 
        type1: Optional[IdentityType] = None, 
        type2: Optional[IdentityType] = None
    ) -> bool:
        """
        Check if two identifiers are equivalent after normalization.
        
        If types are not provided, they will be auto-detected.
        Only compares identifiers of the same type.
        
        Args:
            id1: First identifier
            id2: Second identifier
            type1: Type of first identifier (optional)
            type2: Type of second identifier (optional)
            
        Returns:
            True if identifiers are equivalent
        """
        norm1, detected_type1 = self.normalize(id1, type1)
        norm2, detected_type2 = self.normalize(id2, type2)
        
        if detected_type1 != detected_type2:
            return False
        
        return norm1 == norm2


# Singleton instance
_normalizer: Optional[IdentityNormalizer] = None


def get_normalizer() -> IdentityNormalizer:
    """Get the singleton normalizer instance."""
    global _normalizer
    if _normalizer is None:
        _normalizer = IdentityNormalizer()
    return _normalizer

