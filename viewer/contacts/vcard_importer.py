"""vCard import functionality."""

import base64
import logging
import quopri
import re
from pathlib import Path
from typing import Optional
from uuid import uuid4

from viewer.db import get_transaction
from viewer.db.enums import IdentityType
from .normalizer import get_normalizer

logger = logging.getLogger(__name__)


class VCardImporter:
    """
    Imports contacts from vCard (.vcf) files.
    
    vCard provides:
    - Full name (FN)
    - Phone numbers (TEL)
    - Email addresses (EMAIL)
    - Photo (PHOTO) - base64 encoded, stored as BLOB in database
    
    Import happens BEFORE message import to pre-populate contacts.
    """
    
    def __init__(self):
        self.normalizer = get_normalizer()
    
    def import_file(self, vcf_path: Path) -> dict:
        """
        Import contacts from a vCard file.
        
        Args:
            vcf_path: Path to .vcf file
            
        Returns:
            Dict with import stats
        """
        if not vcf_path.exists():
            raise FileNotFoundError(f"vCard file not found: {vcf_path}")
        
        return self.import_text(vcf_path.read_text(encoding='utf-8-sig', errors='replace'))
    
    def import_text(self, content: str) -> dict:
        """
        Import contacts from the content of a vCard file.
        
        Returns:
            Dict with import stats, in `card_contacts` the IDs of the contacts
            that each card's phones and emails belong to, and in `card_identities`
            the (type, normalized value) of all those phones and emails
        """
        stats = {
            "contacts_created": 0,
            "contacts_updated": 0,
            "identities_added": 0,
            "photos_imported": 0,
            "skipped_no_identifiers": 0,
            "errors": 0,
            "card_contacts": [],
            "card_identities": set(),
        }
        
        vcards, skipped = self._parse_vcards(content)
        stats["skipped_no_identifiers"] = skipped
        
        logger.info(f"Parsed {len(vcards)} vCards (skipped {skipped} with no phone/email)")
        
        for vcard in vcards:
            try:
                result = self._import_vcard(vcard)
                if result['created']:
                    stats['contacts_created'] += 1
                else:
                    stats['contacts_updated'] += 1
                stats['identities_added'] += result['identities_added']
                if result['photo_imported']:
                    stats['photos_imported'] += 1
                stats['card_contacts'].append(result['contact_ids'])
                stats['card_identities'].update(result['identities'])
            except Exception as e:
                logger.warning(f"Failed to import vCard: {e}")
                stats['errors'] += 1
        
        logger.info(
            f"vCard import complete: {stats['contacts_created']} created, "
            f"{stats['contacts_updated']} updated, {stats['identities_added']} identities"
        )
        
        return stats
    
    def _parse_vcards(self, content: str) -> tuple[list[dict], int]:
        """
        Parse vCard file content into list of vCard dicts.
        
        Args:
            content: Raw vCard file content
            
        Returns:
            Tuple of (list of parsed vCard dictionaries, count of skipped entries)
        """
        vcards = []
        skipped = 0
        current: Optional[dict] = None
        photo_buffer: list[str] = []
        in_photo = False
        
        # Undo quoted-printable and vCard line wrapping before looking at lines
        content = content.replace('\r\n', '\n').replace('\r', '\n')
        content = re.sub(r'\n[ \t]', '', content)
        content = re.sub(
            r'^[^:\n]*ENCODING=QUOTED-PRINTABLE[^:\n]*:(?:[^\n]*=\n)+',
            lambda match: match.group().replace('=\n', ''),
            content,
            flags=re.IGNORECASE | re.MULTILINE,
        )
        
        for line in content.split('\n'):
            line = line.strip()
            
            if line.upper() == 'BEGIN:VCARD':
                current = {
                    'name': None,
                    'phones': [],
                    'emails': [],
                    'photo': None,
                }
                photo_buffer = []
                in_photo = False
            elif current is None:
                continue
            elif line.upper() == 'END:VCARD':
                if photo_buffer:
                    current['photo'] = ''.join(photo_buffer)
                # Only import vCards that have at least one phone OR email
                # Contacts with only a name cannot be matched to messages
                if current['phones'] or current['emails']:
                    vcards.append(current)
                elif current['name']:
                    # Track skipped contacts that had a name but no identifiers
                    skipped += 1
                    logger.debug("Skipping a vCard with a name but no phone or email")
                current = None
            elif in_photo and ':' not in line:
                # Some apps wrap photos without marking the lines
                photo_buffer.append(line)
            else:
                in_photo = self._parse_vcard_line(line, current, photo_buffer)
        
        return vcards, skipped
    
    def _parse_vcard_line(self, line: str, vcard: dict, photo_buffer: list[str]) -> bool:
        """
        Parse a single vCard property line.
        
        Args:
            line: Line to parse
            vcard: vCard dict to update
            photo_buffer: Buffer for photo data, which may go on in the next lines
            
        Returns:
            True if the line starts photo data
        """
        # [group.]NAME[;parameters]:value
        match = re.match(r'(?:[\w-]+\.)?([\w-]+)((?:;(?:"[^"]*"|[^":])*)?):(.*)$', line)
        if not match:
            return False
        
        prop, params, value = match.group(1).upper(), match.group(2).upper(), match.group(3)
        if 'QUOTED-PRINTABLE' in params:
            value = quopri.decodestring(value.encode()).decode('utf-8', errors='replace')
        
        if prop == 'FN':
            vcard['name'] = self._unescape(value).strip() or vcard['name']
        
        elif prop == 'N' and not vcard['name']:
            # Used if there is no FN: family;given;middle;prefix;suffix
            parts = [self._unescape(part).strip() for part in re.split(r'(?<!\\);', value)]
            family, given, middle = (parts + ['', '', ''])[:3]
            vcard['name'] = ' '.join(filter(None, (given, middle, family))) or None
        
        elif prop == 'TEL':
            # vCard 4 has URIs: "tel:+1-404-555-1234;ext=5"
            phone = re.sub(r'^tel:', '', self._unescape(value).strip(), flags=re.IGNORECASE)
            phone = phone.split(';')[0]
            if re.search(r'\d', phone):
                vcard['phones'].append(phone)
        
        elif prop == 'EMAIL':
            email = re.sub(r'^mailto:', '', self._unescape(value).strip(), flags=re.IGNORECASE)
            if '@' in email:
                vcard['emails'].append(email)
        
        elif prop == 'PHOTO':
            data_uri = re.match(r'data:[^,]*;base64,(.*)$', value, flags=re.IGNORECASE)
            if data_uri:
                photo_buffer[:] = [data_uri.group(1)]
                return True
            if re.search(r'ENCODING="?(BASE64|B)\b', params) or ';BASE64' in params:
                photo_buffer[:] = [value] if value else []
                return True
        
        return False
    
    @staticmethod
    def _unescape(value: str) -> str:
        """Undo vCard escaping of commas, semicolons, backslashes and line breaks."""
        return re.sub(
            r'\\(.)', lambda match: ' ' if match.group(1) in 'nN' else match.group(1), value
        )
    
    def _import_vcard(self, vcard: dict) -> dict:
        """
        Import a single vCard entry.
        
        Args:
            vcard: Parsed vCard dictionary
            
        Returns:
            Dict with created, identities_added, photo_imported, and contact_ids: the
            contact of the card first, then others that have a phone or email of it.
            Also identities, the (type, normalized value) of its phones and emails.
        """
        result = {
            'created': False,
            'identities_added': 0,
            'photo_imported': False,
            'contact_ids': [],
            'identities': [],
        }
        
        # Check for existing contact by phone or email
        contact_id = None
        
        with get_transaction() as conn:
            # Try to find existing contact by phone
            for phone in vcard['phones']:
                normalized, _ = self.normalizer.normalize(phone, IdentityType.PHONE)
                row = conn.execute(
                    """SELECT contact_id FROM contact_identities 
                       WHERE identity_type = 'phone' AND identity_value = ?""",
                    (normalized,)
                ).fetchone()
                if row:
                    contact_id = row['contact_id']
                    break
            
            # Try email if no phone match
            if not contact_id:
                for email in vcard['emails']:
                    normalized, _ = self.normalizer.normalize(email, IdentityType.EMAIL)
                    row = conn.execute(
                        """SELECT contact_id FROM contact_identities 
                           WHERE identity_type = 'email' AND identity_value = ?""",
                        (normalized,)
                    ).fetchone()
                    if row:
                        contact_id = row['contact_id']
                        break
            
            # Create new contact if not found
            if not contact_id:
                contact_id = str(uuid4())
                # Compute collapsed name for fuzzy matching
                collapsed_name = None
                if vcard['name']:
                    collapsed_name = self.normalizer.collapse_for_matching(vcard['name'])
                    if len(collapsed_name) < 4:
                        collapsed_name = None
                conn.execute(
                    """INSERT INTO contacts (id, display_name, display_name_source, collapsed_name, created_at, updated_at)
                       VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))""",
                    (contact_id, vcard['name'], 'vcard' if vcard['name'] else None, collapsed_name)
                )
                result['created'] = True
            elif vcard['name']:
                # Update display name if we have a vCard name and contact exists
                # vCard is authoritative UNLESS user has manually set the name
                # Also update collapsed_name for fuzzy matching
                collapsed_name = self.normalizer.collapse_for_matching(vcard['name'])
                if len(collapsed_name) < 4:
                    collapsed_name = None
                conn.execute(
                    """UPDATE contacts 
                       SET display_name = ?, display_name_source = 'vcard', collapsed_name = ?, updated_at = datetime('now')
                       WHERE id = ? AND (display_name_source IS NULL OR display_name_source != 'user')""",
                    (vcard['name'], collapsed_name, contact_id)
                )
            
            contact_ids = [contact_id]
            
            # Add phone identities
            for phone in vcard['phones']:
                normalized, _ = self.normalizer.normalize(phone, IdentityType.PHONE)
                result['identities'].append(('phone', normalized))
                # Check if identity already exists
                existing = conn.execute(
                    """SELECT contact_id FROM contact_identities 
                       WHERE identity_type = 'phone' AND identity_value = ?""",
                    (normalized,)
                ).fetchone()
                
                if existing:
                    contact_ids.append(existing['contact_id'])
                else:
                    conn.execute(
                        """INSERT INTO contact_identities 
                           (id, contact_id, platform, identity_type, identity_value, created_at)
                           VALUES (?, ?, 'vcard', 'phone', ?, datetime('now'))""",
                        (str(uuid4()), contact_id, normalized)
                    )
                    result['identities_added'] += 1
            
            # Add email identities
            for email in vcard['emails']:
                normalized, _ = self.normalizer.normalize(email, IdentityType.EMAIL)
                result['identities'].append(('email', normalized))
                existing = conn.execute(
                    """SELECT contact_id FROM contact_identities 
                       WHERE identity_type = 'email' AND identity_value = ?""",
                    (normalized,)
                ).fetchone()
                
                if existing:
                    contact_ids.append(existing['contact_id'])
                else:
                    conn.execute(
                        """INSERT INTO contact_identities 
                           (id, contact_id, platform, identity_type, identity_value, created_at)
                           VALUES (?, ?, 'vcard', 'email', ?, datetime('now'))""",
                        (str(uuid4()), contact_id, normalized)
                    )
                    result['identities_added'] += 1
            
            result['contact_ids'] = list(dict.fromkeys(contact_ids))
            
            # Import photo
            if vcard['photo']:
                photo_imported = self._import_photo(contact_id, vcard['photo'], conn)
                result['photo_imported'] = photo_imported
        
        return result
    
    def _import_photo(self, contact_id: str, photo_data: str, conn) -> bool:
        """
        Import base64 photo data directly into the database.
        
        Only updates photo if not user-set (respects photo_source priority).
        
        Args:
            contact_id: Contact to attach photo to
            photo_data: Base64 encoded photo data
            conn: Database connection
            
        Returns:
            True if photo was imported successfully
        """
        try:
            # Clean up base64 data (remove whitespace)
            clean_data = ''.join(photo_data.split())
            
            # Decode base64 to bytes
            photo_bytes = base64.b64decode(clean_data)
            
            # Store photo bytes directly in database
            # Only update if photo is not user-set
            result = conn.execute(
                """UPDATE contacts SET photo_data = ?, photo_source = 'vcard'
                   WHERE id = ? AND (photo_source IS NULL OR photo_source != 'user')""",
                (photo_bytes, contact_id)
            )
            
            if result.rowcount > 0:
                logger.debug(f"Imported photo for contact {contact_id}")
                return True
            else:
                logger.debug(f"Skipped photo for contact {contact_id} (user-set photo preserved)")
                return False
        except Exception as e:
            logger.warning(f"Failed to import photo for {contact_id}: {e}")
            return False

