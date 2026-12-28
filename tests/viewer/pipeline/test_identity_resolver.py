"""Tests for identity resolver."""

from unittest.mock import MagicMock, patch

from viewer.pipeline.identity_resolver import IdentityResolver
from viewer.processors.types import MeIdentity
from viewer.db.enums import Platform, IdentityType


class TestIdentityResolverInit:
    """Tests for IdentityResolver initialization."""
    
    def test_init_creates_empty_cache(self):
        """Test that initialization creates empty cache."""
        resolver = IdentityResolver()
        
        assert resolver._identity_cache == {}
        assert resolver._me_contact_id is None
        assert resolver._me_identities == set()


class TestIdentityResolverMeIdentity:
    """Tests for "me" identity handling."""
    
    def test_register_me_identity_adds_to_set(self):
        """Test registering a 'me' identity."""
        resolver = IdentityResolver()
        me = MeIdentity(
            platform=Platform.IMESSAGE,
            identifier="+14045551234",
            display_name="Me",
        )
        
        resolver.register_me_identity(me)
        
        # Should be in the set (normalized)
        assert len(resolver._me_identities) == 1
    
    def test_register_multiple_me_identities(self):
        """Test registering multiple 'me' identities."""
        resolver = IdentityResolver()
        
        resolver.register_me_identity(MeIdentity(
            platform=Platform.IMESSAGE,
            identifier="+14045551234",
            display_name="Me",
        ))
        resolver.register_me_identity(MeIdentity(
            platform=Platform.INSTAGRAM,
            identifier="@myusername",
            display_name="Me",
        ))
        
        assert len(resolver._me_identities) == 2


class TestIdentityResolverResolve:
    """Tests for identity resolution."""
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_resolve_creates_new_identity(self, mock_get_conn):
        """Test resolving a new identifier creates identity."""
        mock_conn = MagicMock()
        # First query: no existing identity
        # Second query: no definitive match
        # Third insert: create contact
        # Fourth insert: create identity
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        identity_id = resolver.resolve(
            platform=Platform.IMESSAGE,
            identifier="+14045551234",
            display_name="John Doe",
        )
        
        assert identity_id is not None
        # Should have called execute for queries and inserts
        assert mock_conn.execute.called
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_resolve_returns_cached_identity(self, mock_get_conn):
        """Test that cached identities are returned without DB lookup."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        
        # First resolve - creates identity
        id1 = resolver.resolve(Platform.IMESSAGE, "+14045551234")
        
        # Reset mock to track second call
        mock_conn.reset_mock()
        
        # Second resolve - should use cache
        id2 = resolver.resolve(Platform.IMESSAGE, "+14045551234")
        
        assert id1 == id2
        # Should not have made new DB calls on second resolve
        mock_conn.execute.assert_not_called()
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_resolve_finds_existing_identity(self, mock_get_conn):
        """Test that existing identities are found."""
        mock_conn = MagicMock()
        # Return existing identity ID
        mock_conn.execute.return_value.fetchone.return_value = {"id": "existing-id"}
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        identity_id = resolver.resolve(Platform.IMESSAGE, "+14045551234")
        
        assert identity_id == "existing-id"


class TestIdentityResolverDefinitiveMatch:
    """Tests for definitive matching (cross-platform merge)."""
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_find_definitive_match_by_phone(self, mock_get_conn):
        """Test finding definitive match by phone number."""
        mock_conn = MagicMock()
        
        # Sequence of returns:
        # 1. _find_identity - no existing identity on this platform
        # 2. _find_definitive_match - found existing contact with same phone
        def execute_side_effect(query, params=None):
            result = MagicMock()
            if "contact_identities" in query and "platform = ?" in query:
                # _find_identity
                result.fetchone.return_value = None
            elif "contact_identities" in query and "identity_type = ?" in query:
                # _find_definitive_match
                result.fetchone.return_value = {"contact_id": "existing-contact"}
            else:
                result.fetchone.return_value = None
            return result
        
        mock_conn.execute = execute_side_effect
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        # Directly test the private method
        result = resolver._find_definitive_match("+14045551234", IdentityType.PHONE)
        
        assert result == "existing-contact"
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_find_definitive_match_username_returns_none(self, mock_get_conn):
        """Test that username lookups don't do definitive matching."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        # Usernames should not do definitive matching
        result = resolver._find_definitive_match("johndoe", IdentityType.USERNAME)
        
        assert result is None


class TestIdentityResolverMeContact:
    """Tests for 'Me' contact handling."""
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_get_or_create_me_contact_creates_new(self, mock_get_conn):
        """Test creating 'Me' contact when it doesn't exist."""
        mock_conn = MagicMock()
        # No existing "Me" contact
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        me_id = resolver._get_or_create_me_contact()
        
        assert me_id is not None
        # Should have inserted
        assert mock_conn.execute.called
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_get_or_create_me_contact_returns_existing(self, mock_get_conn):
        """Test returning existing 'Me' contact."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {"id": "me-contact-id"}
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        me_id = resolver._get_or_create_me_contact()
        
        assert me_id == "me-contact-id"
    
    @patch('viewer.pipeline.identity_resolver.get_connection')
    def test_me_contact_cached(self, mock_get_conn):
        """Test that 'Me' contact ID is cached."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {"id": "me-contact-id"}
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        resolver = IdentityResolver()
        
        # First call
        id1 = resolver._get_or_create_me_contact()
        
        # Reset mock
        mock_conn.reset_mock()
        
        # Second call should use cache
        id2 = resolver._get_or_create_me_contact()
        
        assert id1 == id2
        mock_conn.execute.assert_not_called()


class TestIdentityResolverClearCache:
    """Tests for cache clearing."""
    
    def test_clear_cache_empties_identity_cache(self):
        """Test that clear_cache empties the identity cache."""
        resolver = IdentityResolver()
        # Simulate cached data
        resolver._identity_cache[(Platform.IMESSAGE, "+14045551234")] = "identity-123"
        
        resolver.clear_cache()
        
        assert resolver._identity_cache == {}
