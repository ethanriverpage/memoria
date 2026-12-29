"""vCard export functionality.

Exports contacts to vCard 3.0 format, including:
- Display name (FN)
- Structured name (N)
- Phone numbers (TEL)
- Email addresses (EMAIL)
- Social media profiles (X-SOCIALPROFILE)
- Photos (PHOTO)

Social media usernames are stored using the X-SOCIALPROFILE property,
which is well-supported by Apple Contacts and other major contact apps.

Format:
    X-SOCIALPROFILE;TYPE=platform;x-user=username:username
"""

import base64
import logging
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Optional

from .display_name import DisplayNameResolver
from viewer.db import get_connection
from viewer.db.enums import Platform, IdentityType

logger = logging.getLogger(__name__)


# Platform type names for X-SOCIALPROFILE
SOCIAL_PROFILE_TYPES = {
    Platform.INSTAGRAM: "instagram",
    Platform.SNAPCHAT: "snapchat",
    Platform.GOOGLE_CHAT: "googlechat",
    Platform.DISCORD: "discord",
    Platform.IMESSAGE: None,  # Uses phone/email, not username
}


class VCardExporter:
    """
    Exports contacts to vCard 3.0 format.

    Features:
    - Exports all contacts with their merged identities
    - Includes social media profiles from platform-specific usernames
    - Includes photos stored in the database
    - Respects user-set display names
    """

    def __init__(self):
        pass

    def export_all(self, output_path: Optional[Path] = None) -> str:
        """
        Export all contacts to vCard format.

        Args:
            output_path: Optional path to write the .vcf file.
                        If not provided, returns the vCard content as a string.

        Returns:
            The vCard content as a string.
        """
        contacts = self._get_all_contacts_with_identities()

        output = StringIO()
        stats = {
            "contacts_exported": 0,
            "phones_exported": 0,
            "emails_exported": 0,
            "social_profiles_exported": 0,
            "photos_exported": 0,
            "skipped_no_identifiers": 0,
        }

        for contact in contacts:
            vcard = self._contact_to_vcard(contact, stats)
            if vcard:
                output.write(vcard)
                stats["contacts_exported"] += 1
            else:
                stats["skipped_no_identifiers"] += 1

        content = output.getvalue()

        if output_path:
            output_path.write_text(content, encoding="utf-8", newline="")
            logger.info(
                "Exported %d contacts to %s (%d phones, %d emails, %d social profiles)",
                stats["contacts_exported"],
                output_path,
                stats["phones_exported"],
                stats["emails_exported"],
                stats["social_profiles_exported"],
            )

        return content

    def export_contact(self, contact_id: str) -> Optional[str]:
        """
        Export a single contact to vCard format.

        Args:
            contact_id: The contact ID to export.

        Returns:
            The vCard content as a string, or None if contact not found.
        """
        contacts = self._get_all_contacts_with_identities(contact_id=contact_id)

        if not contacts:
            return None

        stats = {}  # Not tracking for single export
        return self._contact_to_vcard(contacts[0], stats)

    def get_export_stats(self) -> dict:
        """
        Get statistics about what would be exported.

        Returns:
            Dict with counts of contacts, identities by type, etc.
        """
        with get_connection() as conn:
            # Total contacts with at least one identity
            contact_count = conn.execute(
                """SELECT COUNT(DISTINCT c.id) 
                   FROM contacts c
                   JOIN contact_identities ci ON ci.contact_id = c.id"""
            ).fetchone()[0]

            # Identity counts by type
            identity_counts = conn.execute(
                """SELECT identity_type, COUNT(*) as cnt
                   FROM contact_identities
                   GROUP BY identity_type"""
            ).fetchall()

            # Contacts with photos
            photo_count = conn.execute(
                """SELECT COUNT(*) FROM contacts WHERE photo_data IS NOT NULL"""
            ).fetchone()[0]

            return {
                "total_contacts": contact_count,
                "phones": next(
                    (
                        r["cnt"]
                        for r in identity_counts
                        if r["identity_type"] == "phone"
                    ),
                    0,
                ),
                "emails": next(
                    (
                        r["cnt"]
                        for r in identity_counts
                        if r["identity_type"] == "email"
                    ),
                    0,
                ),
                "usernames": next(
                    (
                        r["cnt"]
                        for r in identity_counts
                        if r["identity_type"] == "username"
                    ),
                    0,
                ),
                "photos": photo_count,
            }

    def _get_all_contacts_with_identities(
        self, contact_id: Optional[str] = None
    ) -> list[dict]:
        """
        Fetch all contacts with their identities.

        Returns list of dicts with:
        - id, display_name, is_me, photo_data
        - identities: list of (platform, identity_type, identity_value, display_name)
        """
        with get_connection() as conn:
            # Build query
            where_clause = ""
            params = []
            if contact_id:
                where_clause = "WHERE c.id = ?"
                params.append(contact_id)

            # Get contacts
            contact_rows = conn.execute(
                f"""SELECT id, display_name, is_me, photo_data
                    FROM contacts c
                    {where_clause}
                    ORDER BY display_name COLLATE NOCASE""",
                params,
            ).fetchall()

            # Get all identities in one query
            identity_rows = conn.execute(
                """SELECT contact_id, platform, identity_type, identity_value, display_name
                   FROM contact_identities
                   ORDER BY contact_id"""
            ).fetchall()

            # Group identities by contact_id
            identities_by_contact: dict[str, list] = {}
            for row in identity_rows:
                cid = row["contact_id"]
                if cid not in identities_by_contact:
                    identities_by_contact[cid] = []
                identities_by_contact[cid].append(
                    {
                        "platform": row["platform"],
                        "identity_type": row["identity_type"],
                        "identity_value": row["identity_value"],
                        "display_name": row["display_name"],
                    }
                )

            # Build result
            contacts = []
            for row in contact_rows:
                contacts.append(
                    {
                        "id": row["id"],
                        "display_name": row["display_name"],
                        "is_me": row["is_me"],
                        "photo_data": row["photo_data"],
                        "identities": identities_by_contact.get(row["id"], []),
                    }
                )

            return contacts

    def _contact_to_vcard(self, contact: dict, stats: dict) -> Optional[str]:
        """
        Convert a contact dict to vCard 3.0 format.

        Returns None if contact has no exportable identities.
        """
        identities = contact.get("identities", [])

        # Skip contacts with no identities
        if not identities:
            return None

        lines = [
            "BEGIN:VCARD",
            "VERSION:3.0",
        ]

        # Full Name (FN) - required in vCard 3.0
        display_name = contact.get("display_name") or DisplayNameResolver().resolve(
            contact["id"]
        )
        lines.append(f"FN:{self._escape_value(display_name)}")

        # Structured Name (N) - family;given;middle;prefix;suffix
        # We parse the display name as best we can
        name_parts = self._parse_name(display_name)
        lines.append(f"N:{name_parts}")

        # Track which values we've already added to avoid duplicates
        added_phones = set()
        added_emails = set()
        added_social = set()

        # Process identities
        for identity in identities:
            identity_type = identity["identity_type"]
            value = identity["identity_value"]
            platform = identity["platform"]

            if identity_type == IdentityType.PHONE.value:
                if value not in added_phones:
                    # Format phone number
                    formatted_phone = self._format_phone(value)
                    lines.append(f"TEL;TYPE=CELL:{formatted_phone}")
                    added_phones.add(value)
                    if "phones_exported" in stats:
                        stats["phones_exported"] = stats.get("phones_exported", 0) + 1

            elif identity_type == IdentityType.EMAIL.value:
                if value not in added_emails:
                    lines.append(f"EMAIL;TYPE=INTERNET:{self._escape_value(value)}")
                    added_emails.add(value)
                    if "emails_exported" in stats:
                        stats["emails_exported"] = stats.get("emails_exported", 0) + 1

            elif identity_type == IdentityType.USERNAME.value:
                # Social media profile
                social_key = (platform, value)
                if social_key not in added_social:
                    social_line = self._format_social_profile(platform, value)
                    if social_line:
                        lines.append(social_line)
                        added_social.add(social_key)
                        if "social_profiles_exported" in stats:
                            stats["social_profiles_exported"] = (
                                stats.get("social_profiles_exported", 0) + 1
                            )

        # Photo
        if contact.get("photo_data"):
            photo_lines = self._format_photo(contact["photo_data"])
            if photo_lines:
                lines.extend(photo_lines)
                if "photos_exported" in stats:
                    stats["photos_exported"] = stats.get("photos_exported", 0) + 1

        # Add revision timestamp
        lines.append(f"REV:{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}")

        lines.append("END:VCARD")

        return "".join(f"{self._fold(line)}\r\n" for line in lines)

    @staticmethod
    def _fold(line: str) -> str:
        """Wrap a line at 75 bytes, as vCard requires, without splitting characters."""
        parts = [""]
        for char in line:
            if len((parts[-1] + char).encode()) > 75:
                parts.append(" ")
            parts[-1] += char
        return "\r\n".join(parts)

    def _escape_value(self, value: str) -> str:
        """Escape special characters in vCard values."""
        if not value:
            return ""
        # Escape backslashes first, then other special chars
        value = value.replace("\\", "\\\\")
        value = value.replace(",", "\\,")
        value = value.replace(";", "\\;")
        value = value.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")
        return value

    def _parse_name(self, display_name: str) -> str:
        """
        Parse display name into structured name components.

        Returns: family;given;middle;prefix;suffix
        """
        if not display_name:
            return ";;;;"

        parts = display_name.strip().split()

        if len(parts) == 0:
            return ";;;;"
        elif len(parts) == 1:
            # Single name - treat as given name
            return f";{self._escape_value(parts[0])};;;"
        elif len(parts) == 2:
            # First Last
            given = self._escape_value(parts[0])
            family = self._escape_value(parts[1])
            return f"{family};{given};;;"
        else:
            # First Middle... Last
            given = self._escape_value(parts[0])
            family = self._escape_value(parts[-1])
            middle = self._escape_value(" ".join(parts[1:-1]))
            return f"{family};{given};{middle};;"

    def _format_phone(self, phone: str) -> str:
        """
        Format phone number for vCard.

        Input is normalized (digits only, possibly with +).
        Output formatted as +X XXX XXX XXXX for readability.
        """
        if not phone:
            return ""

        # If it starts with +1 and is 11 digits, format as US number
        if phone.startswith("+1") and len(phone) == 12:
            # +14045551234 -> +1 (404) 555-1234
            return f"+1 ({phone[2:5]}) {phone[5:8]}-{phone[8:]}"
        elif phone.startswith("+") and len(phone) >= 10:
            # International: +CC XXX XXX XXXX
            return phone
        elif len(phone) == 10 and phone.isdigit():
            # US number without country code
            return f"({phone[:3]}) {phone[3:6]}-{phone[6:]}"
        else:
            # Return as-is
            return phone

    def _format_social_profile(self, platform: str, username: str) -> Optional[str]:
        """
        Format a social media profile as X-SOCIALPROFILE.

        Format:
            X-SOCIALPROFILE;TYPE=platform;x-user=username:username

        The x-user parameter contains the username which contact apps display.
        The value after the colon is just repeated for valid vCard syntax.
        This format is compatible with Apple Contacts and other major apps.
        """
        if not username:
            return None

        # Get platform type name
        try:
            platform_enum = Platform(platform)
            platform_type = SOCIAL_PROFILE_TYPES.get(platform_enum)
        except ValueError:
            platform_type = None

        # Use normalized platform name if no specific type defined
        if platform_type is None:
            platform_type = platform.lower().replace("_", "")

        # Quotes and control characters cannot appear in a parameter, even escaped
        parameter = "".join(c for c in username if c.isprintable() and c != '"')
        if any(c in parameter for c in ",;:"):
            parameter = f'"{parameter}"'
        value = self._escape_value(username)
        return f"X-SOCIALPROFILE;TYPE={platform_type};x-user={parameter}:{value}"

    def _format_photo(self, photo_data: bytes) -> list[str]:
        """
        Format photo data as a vCard PHOTO property.

        Returns list of lines.
        """
        if not photo_data:
            return []

        # Detect image type from magic bytes
        if photo_data[:2] == b"\xff\xd8":
            photo_type = "JPEG"
        elif photo_data[:8] == b"\x89PNG\r\n\x1a\n":
            photo_type = "PNG"
        else:
            photo_type = "JPEG"  # Default to JPEG

        # Encode as base64
        b64_data = base64.b64encode(photo_data).decode("ascii")

        return [f"PHOTO;ENCODING=b;TYPE={photo_type}:{b64_data}"]


# Module-level function for convenience
def export_contacts(output_path: Optional[Path] = None) -> str:
    """Export all contacts to vCard format."""
    exporter = VCardExporter()
    return exporter.export_all(output_path)
