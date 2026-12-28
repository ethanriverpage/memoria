"""Unit tests for display name resolver."""

from unittest.mock import MagicMock, patch

from viewer.contacts.display_name import DisplayNameResolver


class TestDisplayNameResolver:
    """Tests for DisplayNameResolver class."""
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_returns_user_set_name(self, mock_get_connection):
        """Test that user-set display name takes priority."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': 'Custom Name',
            'is_me': False,
        }
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('contact-123')
        
        assert result == 'Custom Name'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_returns_me_for_me_contact(self, mock_get_connection):
        """Test that Me contact without display name returns 'Me'."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': None,
            'is_me': True,
        }
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('me-contact')
        
        assert result == 'Me'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_returns_unknown_for_missing_contact(self, mock_get_connection):
        """Test that missing contact returns 'Unknown'."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('nonexistent')
        
        assert result == 'Unknown'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_prefers_first_last_format_name(self, mock_get_connection):
        """Test that First Last format names are preferred."""
        mock_conn = MagicMock()
        
        # First call: get contact
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': None,
            'is_me': False,
        }
        # Second call: get identities
        mock_conn.execute.return_value.fetchall.return_value = [
            {
                'platform': 'instagram',
                'identity_type': 'username',
                'identity_value': 'john123',
                'display_name': 'John Smith',  # First Last format
                'created_at': '2024-01-01',
            },
            {
                'platform': 'snapchat',
                'identity_type': 'username',
                'identity_value': 'jsmith',
                'display_name': 'johnny2cool',  # Not First Last
                'created_at': '2024-01-02',
            },
        ]
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('contact-123')
        
        assert result == 'John Smith'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_falls_back_to_any_display_name(self, mock_get_connection):
        """Test fallback to any platform display name if no First Last format."""
        mock_conn = MagicMock()
        
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': None,
            'is_me': False,
        }
        mock_conn.execute.return_value.fetchall.return_value = [
            {
                'platform': 'instagram',
                'identity_type': 'username',
                'identity_value': 'cooluser123',
                'display_name': 'CoolUser',  # Not First Last, but still a display name
                'created_at': '2024-01-01',
            },
        ]
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('contact-123')
        
        assert result == 'CoolUser'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_falls_back_to_email_identity(self, mock_get_connection):
        """Test fallback to email when no display names available."""
        mock_conn = MagicMock()
        
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': None,
            'is_me': False,
        }
        mock_conn.execute.return_value.fetchall.return_value = [
            {
                'platform': 'google_chat',
                'identity_type': 'email',
                'identity_value': 'user@example.com',
                'display_name': None,
                'created_at': '2024-01-01',
            },
        ]
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('contact-123')
        
        assert result == 'user@example.com'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_falls_back_to_formatted_phone(self, mock_get_connection):
        """Test fallback to formatted phone number."""
        mock_conn = MagicMock()
        
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': None,
            'is_me': False,
        }
        mock_conn.execute.return_value.fetchall.return_value = [
            {
                'platform': 'imessage',
                'identity_type': 'phone',
                'identity_value': '+14045551234',
                'display_name': None,
                'created_at': '2024-01-01',
            },
        ]
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('contact-123')
        
        assert result == '+1 (404) 555-1234'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_falls_back_to_username(self, mock_get_connection):
        """Test fallback to username with @ prefix."""
        mock_conn = MagicMock()
        
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': None,
            'is_me': False,
        }
        mock_conn.execute.return_value.fetchall.return_value = [
            {
                'platform': 'instagram',
                'identity_type': 'username',
                'identity_value': 'testuser',
                'display_name': None,
                'created_at': '2024-01-01',
            },
        ]
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('contact-123')
        
        assert result == '@testuser'
    
    @patch('viewer.contacts.display_name.get_connection')
    def test_resolve_returns_unknown_for_no_identities(self, mock_get_connection):
        """Test that contact without identities returns 'Unknown'."""
        mock_conn = MagicMock()
        
        mock_conn.execute.return_value.fetchone.return_value = {
            'display_name': None,
            'is_me': False,
        }
        mock_conn.execute.return_value.fetchall.return_value = []
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = DisplayNameResolver()
        result = resolver.resolve('contact-123')
        
        assert result == 'Unknown'


class TestFirstLastFormat:
    """Tests for first-last name format detection."""
    
    def test_is_first_last_format_true(self):
        """Test valid First Last format names."""
        resolver = DisplayNameResolver()
        
        assert resolver._is_first_last_format('John Smith') is True
        assert resolver._is_first_last_format('Mary Jane') is True
        assert resolver._is_first_last_format('Alice Brown') is True
    
    def test_is_first_last_format_false(self):
        """Test names that are not First Last format."""
        resolver = DisplayNameResolver()
        
        # Single words
        assert resolver._is_first_last_format('John') is False
        
        # All lowercase
        assert resolver._is_first_last_format('john smith') is False
        
        # Three words
        assert resolver._is_first_last_format('John Bob Smith') is False
        
        # Empty/None
        assert resolver._is_first_last_format('') is False
        assert resolver._is_first_last_format(None) is False
        
        # Usernames
        assert resolver._is_first_last_format('cooluser123') is False


class TestPhoneFormatting:
    """Tests for phone number formatting."""
    
    def test_format_us_phone(self):
        """Test US phone number formatting."""
        resolver = DisplayNameResolver()
        
        result = resolver._format_phone('+14045551234')
        
        assert result == '+1 (404) 555-1234'
    
    def test_format_phone_without_plus(self):
        """Test phone number without plus prefix."""
        resolver = DisplayNameResolver()
        
        result = resolver._format_phone('4045551234')
        
        assert result == '4045551234'  # No formatting
    
    def test_format_international_phone(self):
        """Test international phone number formatting."""
        resolver = DisplayNameResolver()
        
        result = resolver._format_phone('+442071234567')
        
        # Should return as-is for non-US numbers
        assert result == '+442071234567'

