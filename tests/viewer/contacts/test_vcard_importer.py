"""Unit tests for vCard import functionality."""

import base64
from unittest.mock import MagicMock, patch

import pytest

from viewer.contacts.vcard_importer import VCardImporter


class TestVCardImporterInit:
    """Tests for VCardImporter initialization."""
    
    def test_init_creates_normalizer(self):
        """Test that importer initializes with normalizer."""
        importer = VCardImporter()
        
        assert importer.normalizer is not None


class TestImportFileValidation:
    """Tests for file validation in import_file."""
    
    def test_import_nonexistent_file_raises(self, tmp_path):
        """Test that importing nonexistent file raises FileNotFoundError."""
        importer = VCardImporter()
        nonexistent = tmp_path / "nonexistent.vcf"
        
        with pytest.raises(FileNotFoundError, match="vCard file not found"):
            importer.import_file(nonexistent)
    
    @patch.object(VCardImporter, '_parse_vcards')
    @patch.object(VCardImporter, '_import_vcard')
    def test_import_file_returns_stats(self, mock_import, mock_parse, tmp_path):
        """Test that import_file returns stats dict."""
        vcf_file = tmp_path / "test.vcf"
        vcf_file.write_text("BEGIN:VCARD\nEND:VCARD")
        
        mock_parse.return_value = ([], 0)
        
        importer = VCardImporter()
        stats = importer.import_file(vcf_file)
        
        assert "contacts_created" in stats
        assert "contacts_updated" in stats
        assert "identities_added" in stats
        assert "photos_imported" in stats
        assert "skipped_no_identifiers" in stats
        assert "errors" in stats


class TestParseVCards:
    """Tests for vCard parsing."""
    
    def test_parse_empty_content(self):
        """Test parsing empty content."""
        importer = VCardImporter()
        
        vcards, skipped = importer._parse_vcards("")
        
        assert vcards == []
        assert skipped == 0
    
    def test_parse_single_vcard(self):
        """Test parsing a single vCard."""
        content = """BEGIN:VCARD
FN:John Smith
TEL:+14045551234
EMAIL:john@example.com
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert vcards[0]['name'] == "John Smith"
        assert "+14045551234" in vcards[0]['phones']
        assert "john@example.com" in vcards[0]['emails']
    
    def test_parse_multiple_vcards(self):
        """Test parsing multiple vCards."""
        content = """BEGIN:VCARD
FN:John Smith
TEL:+14045551234
END:VCARD
BEGIN:VCARD
FN:Jane Doe
TEL:+14045555678
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 2
        assert vcards[0]['name'] == "John Smith"
        assert vcards[1]['name'] == "Jane Doe"
    
    def test_parse_vcard_with_multiple_phones(self):
        """Test parsing vCard with multiple phone numbers."""
        content = """BEGIN:VCARD
FN:John Smith
TEL:+14045551234
TEL:+14045555678
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert len(vcards[0]['phones']) == 2
        assert "+14045551234" in vcards[0]['phones']
        assert "+14045555678" in vcards[0]['phones']
    
    def test_parse_vcard_with_multiple_emails(self):
        """Test parsing vCard with multiple email addresses."""
        content = """BEGIN:VCARD
FN:John Smith
EMAIL:john@example.com
EMAIL:john.smith@work.com
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert len(vcards[0]['emails']) == 2
    
    def test_parse_skips_vcard_without_identifiers(self):
        """Test that vCards without phone or email are skipped."""
        content = """BEGIN:VCARD
FN:No Contact Info Person
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 0
        assert skipped == 1
    
    def test_parse_tel_with_type_prefix(self):
        """Test parsing TEL with type prefix."""
        content = """BEGIN:VCARD
FN:John Smith
TEL;TYPE=CELL:+14045551234
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert "+14045551234" in vcards[0]['phones']
    
    def test_parse_email_with_type_prefix(self):
        """Test parsing EMAIL with type prefix."""
        content = """BEGIN:VCARD
FN:John Smith
EMAIL;TYPE=WORK:john@work.com
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert "john@work.com" in vcards[0]['emails']
    
    def test_parse_fn_with_charset(self):
        """Test parsing FN with charset prefix."""
        content = """BEGIN:VCARD
FN;CHARSET=UTF-8:John Smith
TEL:+14045551234
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert vcards[0]['name'] == "John Smith"
    
    def test_parse_photo_base64(self):
        """Test parsing base64 encoded photo."""
        # Small base64 encoded data
        photo_data = base64.b64encode(b'test photo data').decode()
        content = f"""BEGIN:VCARD
FN:John Smith
TEL:+14045551234
PHOTO;ENCODING=BASE64:{photo_data}
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert vcards[0]['photo'] is not None
    
    def test_parse_handles_invalid_email(self):
        """Test that invalid emails (no @) are skipped."""
        content = """BEGIN:VCARD
FN:John Smith
TEL:+14045551234
EMAIL:not-an-email
END:VCARD"""
        
        importer = VCardImporter()
        vcards, skipped = importer._parse_vcards(content)
        
        assert len(vcards) == 1
        assert len(vcards[0]['emails']) == 0  # Invalid email skipped


class TestParseVCardLine:
    """Tests for individual vCard line parsing."""
    
    def test_parse_fn_line(self):
        """Test parsing FN line."""
        importer = VCardImporter()
        vcard = {'name': None, 'phones': [], 'emails': [], 'photo': None}
        
        importer._parse_vcard_line("FN:John Smith", vcard, [])
        
        assert vcard['name'] == "John Smith"
    
    def test_parse_tel_line(self):
        """Test parsing TEL line."""
        importer = VCardImporter()
        vcard = {'name': None, 'phones': [], 'emails': [], 'photo': None}
        
        importer._parse_vcard_line("TEL:+14045551234", vcard, [])
        
        assert "+14045551234" in vcard['phones']
    
    def test_parse_email_line(self):
        """Test parsing EMAIL line."""
        importer = VCardImporter()
        vcard = {'name': None, 'phones': [], 'emails': [], 'photo': None}
        
        importer._parse_vcard_line("EMAIL:test@example.com", vcard, [])
        
        assert "test@example.com" in vcard['emails']
    
    def test_parse_photo_returns_true(self):
        """Test that PHOTO line returns True (in photo mode)."""
        importer = VCardImporter()
        vcard = {'name': None, 'phones': [], 'emails': [], 'photo': None}
        photo_buffer = []
        
        result = importer._parse_vcard_line("PHOTO;ENCODING=BASE64:abc123", vcard, photo_buffer)
        
        assert result is True
        assert "abc123" in photo_buffer
    
    def test_parse_non_photo_returns_false(self):
        """Test that non-PHOTO lines return False."""
        importer = VCardImporter()
        vcard = {'name': None, 'phones': [], 'emails': [], 'photo': None}
        
        result = importer._parse_vcard_line("FN:John", vcard, [])
        
        assert result is False


class TestImportVCard:
    """Tests for importing a single vCard entry."""
    
    @patch('viewer.contacts.vcard_importer.get_transaction')
    def test_import_creates_new_contact(self, mock_get_transaction):
        """Test that importing creates new contact when none exists."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        importer = VCardImporter()
        vcard = {
            'name': 'John Smith',
            'phones': ['+14045551234'],
            'emails': [],
            'photo': None,
        }
        
        result = importer._import_vcard(vcard)
        
        assert result['created'] is True
    
    @patch('viewer.contacts.vcard_importer.get_transaction')
    def test_import_finds_existing_by_phone(self, mock_get_transaction):
        """Test that import finds existing contact by phone."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchone_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Found by phone
                return {'contact_id': 'existing-123'}
            return None
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        importer = VCardImporter()
        vcard = {
            'name': 'John Smith',
            'phones': ['+14045551234'],
            'emails': [],
            'photo': None,
        }
        
        result = importer._import_vcard(vcard)
        
        assert result['created'] is False
    
    @patch('viewer.contacts.vcard_importer.get_transaction')
    def test_import_adds_identities(self, mock_get_transaction):
        """Test that import adds phone and email identities."""
        mock_conn = MagicMock()
        # No existing contact or identities
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        importer = VCardImporter()
        vcard = {
            'name': 'John Smith',
            'phones': ['+14045551234'],
            'emails': ['john@example.com'],
            'photo': None,
        }
        
        result = importer._import_vcard(vcard)
        
        # Should have added 2 identities (1 phone + 1 email)
        assert result['identities_added'] == 2


class TestImportPhoto:
    """Tests for photo import functionality."""
    
    def test_import_photo_decodes_base64(self):
        """Test that photo import decodes base64 data."""
        mock_conn = MagicMock()
        mock_result = MagicMock()
        mock_result.rowcount = 1
        mock_conn.execute.return_value = mock_result
        
        importer = VCardImporter()
        photo_data = base64.b64encode(b'test photo bytes').decode()
        
        result = importer._import_photo("contact-123", photo_data, mock_conn)
        
        assert result is True
    
    def test_import_photo_handles_whitespace(self):
        """Test that photo import handles whitespace in base64."""
        mock_conn = MagicMock()
        mock_result = MagicMock()
        mock_result.rowcount = 1
        mock_conn.execute.return_value = mock_result
        
        importer = VCardImporter()
        # Base64 with whitespace
        raw = base64.b64encode(b'test photo').decode()
        photo_data = f"{raw[:4]} {raw[4:8]}\n{raw[8:]}"
        
        result = importer._import_photo("contact-123", photo_data, mock_conn)
        
        assert result is True
    
    def test_import_photo_respects_user_set(self):
        """Test that photo is not overwritten if user-set."""
        mock_conn = MagicMock()
        mock_result = MagicMock()
        mock_result.rowcount = 0  # No rows updated (user-set preserved)
        mock_conn.execute.return_value = mock_result
        
        importer = VCardImporter()
        photo_data = base64.b64encode(b'test photo').decode()
        
        result = importer._import_photo("contact-123", photo_data, mock_conn)
        
        assert result is False
    
    def test_import_photo_handles_invalid_base64(self):
        """Test that invalid base64 is handled gracefully."""
        mock_conn = MagicMock()
        
        importer = VCardImporter()
        
        result = importer._import_photo("contact-123", "not valid base64!!!", mock_conn)
        
        assert result is False


class TestImportFileIntegration:
    """Integration-style tests for import_file."""
    
    @patch('viewer.contacts.vcard_importer.get_transaction')
    def test_import_file_counts_created(self, mock_get_transaction, tmp_path):
        """Test that import_file correctly counts created contacts."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        vcf_content = """BEGIN:VCARD
FN:John Smith
TEL:+14045551234
END:VCARD
BEGIN:VCARD
FN:Jane Doe
EMAIL:jane@example.com
END:VCARD"""
        
        vcf_file = tmp_path / "test.vcf"
        vcf_file.write_text(vcf_content)
        
        importer = VCardImporter()
        stats = importer.import_file(vcf_file)
        
        assert stats['contacts_created'] == 2
    
    @patch('viewer.contacts.vcard_importer.get_transaction')
    def test_import_file_handles_errors(self, mock_get_transaction, tmp_path):
        """Test that import_file counts errors and continues."""
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = Exception("Database error")
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        vcf_content = """BEGIN:VCARD
FN:John Smith
TEL:+14045551234
END:VCARD"""
        
        vcf_file = tmp_path / "test.vcf"
        vcf_file.write_text(vcf_content)
        
        importer = VCardImporter()
        stats = importer.import_file(vcf_file)
        
        assert stats['errors'] == 1
    
    def test_import_file_counts_skipped(self, tmp_path):
        """Test that import_file counts skipped vCards."""
        vcf_content = """BEGIN:VCARD
FN:No Identifiers Person
END:VCARD
BEGIN:VCARD
FN:Another No ID
END:VCARD"""
        
        vcf_file = tmp_path / "test.vcf"
        vcf_file.write_text(vcf_content)
        
        importer = VCardImporter()
        stats = importer.import_file(vcf_file)
        
        assert stats['skipped_no_identifiers'] == 2
        assert stats['contacts_created'] == 0

