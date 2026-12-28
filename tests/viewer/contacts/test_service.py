"""Unit tests for contact service."""

from unittest.mock import MagicMock, patch

from viewer.contacts.service import ContactService, get_contact_service


class TestContactServiceGetContact:
    """Tests for ContactService.get_contact method."""
    
    @patch('viewer.contacts.service.get_connection')
    def test_get_contact_returns_contact_with_identities(self, mock_get_connection):
        """Test that get_contact returns ContactWithIdentities."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {
            'id': 'contact-123',
            'display_name': 'Test User',
            'is_me': False,
            'photo_data': None,
            'message_count': 100,
            'first_message_at': '2024-01-01T00:00:00',
            'last_message_at': '2024-01-15T12:00:00',
        }
        mock_conn.execute.return_value.fetchall.return_value = [
            {
                'id': 'identity-1',
                'contact_id': 'contact-123',
                'platform': 'imessage',
                'identity_type': 'phone',
                'identity_value': '+15551234567',
                'display_name': 'Test User',
                'is_primary': True,
                'in_weaver': 0,
            }
        ]
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        service = ContactService()
        contact = service.get_contact('contact-123')
        
        assert contact is not None
        assert contact.id == 'contact-123'
        assert contact.display_name == 'Test User'
        assert len(contact.identities) == 1
    
    @patch('viewer.contacts.service.get_connection')
    def test_get_contact_returns_none_for_unknown(self, mock_get_connection):
        """Test that get_contact returns None for unknown contact."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        service = ContactService()
        contact = service.get_contact('unknown-id')
        
        assert contact is None


class TestContactServiceListContacts:
    """Tests for ContactService.list_contacts method."""
    
    @patch('viewer.contacts.service.get_connection')
    def test_list_contacts_returns_paginated_results(self, mock_get_connection):
        """Test that list_contacts returns paginated results."""
        mock_conn = MagicMock()
        
        # Mock count query
        mock_conn.execute.return_value.fetchone.side_effect = [
            {'cnt': 2},  # Total count
        ]
        
        # Mock contacts query
        mock_conn.execute.return_value.fetchall.side_effect = [
            [
                {
                    'id': 'contact-1',
                    'display_name': 'User 1',
                    'is_me': False,
                    'photo_data': None,
                    'message_count': 50,
                    'first_message_at': None,
                    'last_message_at': None,
                },
                {
                    'id': 'contact-2',
                    'display_name': 'User 2',
                    'is_me': False,
                    'photo_data': None,
                    'message_count': 30,
                    'first_message_at': None,
                    'last_message_at': None,
                },
            ],
            [],  # First contact identities
            [],  # Second contact identities
        ]
        
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        service = ContactService()
        contacts, total = service.list_contacts(limit=10)
        
        assert total == 2
        assert len(contacts) == 2


class TestContactServiceUpdateDisplayName:
    """Tests for ContactService.update_display_name method."""
    
    @patch('viewer.contacts.service.get_transaction')
    def test_update_display_name_executes_update(self, mock_get_transaction):
        """Test that update_display_name executes UPDATE query."""
        mock_conn = MagicMock()
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        service = ContactService()
        service.update_display_name('contact-123', 'New Name')
        
        # Verify UPDATE was called
        call_args = mock_conn.execute.call_args
        assert 'UPDATE contacts' in call_args[0][0]
        assert 'contact-123' in call_args[0][1]
        assert 'New Name' in call_args[0][1]


class TestContactServiceMerge:
    """Tests for ContactService.merge_contacts method."""
    
    def test_merge_contacts_delegates_to_merger(self):
        """Test that merge_contacts delegates to ContactMerger."""
        service = ContactService()
        service.merger = MagicMock()
        service.merger.merge.return_value = 'merged-contact-id'
        service.matcher = MagicMock()
        service._cleanup_suggestions_for_contact = MagicMock(return_value=0)
        
        result = service.merge_contacts('source-id', 'target-id')
        
        service.merger.merge.assert_called_once_with('source-id', 'target-id')
        service.matcher.regenerate_suggestions_for_contact.assert_called_once_with('merged-contact-id')
        assert result == 'merged-contact-id'


class TestContactServiceUnmerge:
    """Tests for ContactService.unmerge_identity method."""
    
    def test_unmerge_identity_delegates_to_merger(self):
        """Test that unmerge_identity delegates to ContactMerger."""
        service = ContactService()
        service.merger = MagicMock()
        service.merger.unmerge.return_value = 'new-contact-id'
        
        result = service.unmerge_identity('contact-id', 'identity-id', 'New Name')
        
        service.merger.unmerge.assert_called_once_with('contact-id', 'identity-id', 'New Name')
        assert result == 'new-contact-id'


class TestContactServiceSuggestedMatches:
    """Tests for ContactService suggested match methods."""
    
    @patch('viewer.contacts.service.get_connection')
    def test_get_suggested_matches_returns_list(self, mock_get_connection):
        """Test that get_suggested_matches returns list of suggestions."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchall.return_value = []
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        service = ContactService()
        suggestions = service.get_suggested_matches()
        
        assert isinstance(suggestions, list)
    
    @patch('viewer.contacts.service.get_transaction')
    def test_generate_suggested_matches_clears_and_regenerates(self, mock_get_transaction):
        """Test that generate_suggested_matches clears pending and regenerates."""
        # Setup mock for clearing
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.execute.return_value.rowcount = 5
        mock_get_transaction.return_value = mock_conn
        
        service = ContactService()
        service.matcher = MagicMock()
        service.matcher.generate_suggestions.return_value = []
        service.matcher.save_suggestions.return_value = 3
        
        result = service.generate_suggested_matches()
        
        # Verify clearing was called
        mock_conn.execute.assert_called_once()
        # Verify generation was called
        service.matcher.generate_suggestions.assert_called_once()
        # Verify result structure
        assert isinstance(result, dict)
        assert result["cleared"] == 5
        assert result["created"] == 3
    
    @patch('viewer.contacts.service.get_connection')
    @patch('viewer.contacts.service.get_transaction')
    def test_accept_suggested_match_merges_contacts(self, mock_get_transaction, mock_get_connection):
        """Test that accept_suggested_match merges the contacts."""
        # Setup mocks
        mock_conn_read = MagicMock()
        mock_conn_read.execute.return_value.fetchone.return_value = {
            'id': 'suggestion-1',
            'contact_a_id': 'contact-a',
            'contact_b_id': 'contact-b',
            'confidence': 0.9,
            'reason': 'Same phone',
            'status': 'pending',
        }
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn_read)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        mock_conn_write = MagicMock()
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn_write)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        service = ContactService()
        service.merger = MagicMock()
        service.merger.merge.return_value = 'contact-b'
        service.matcher = MagicMock()
        service._cleanup_suggestions_for_contact = MagicMock(return_value=0)
        
        result = service.accept_suggested_match('suggestion-1')
        
        # Verify merge was called with correct arguments including new audit trail params
        service.merger.merge.assert_called_once_with(
            'contact-a', 
            'contact-b',
            merge_type='suggestion',
            reason='Same phone',
            triggered_by='user',
        )
        # Verify suggestions were regenerated for merged contact
        service.matcher.regenerate_suggestions_for_contact.assert_called_once_with('contact-b')
        assert result == 'contact-b'
    
    @patch('viewer.contacts.service.get_transaction')
    def test_reject_suggested_match_updates_status(self, mock_get_transaction):
        """Test that reject_suggested_match marks suggestion as rejected."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.rowcount = 1
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        service = ContactService()
        service.reject_suggested_match('suggestion-1')
        
        call_args = mock_conn.execute.call_args
        assert 'UPDATE suggested_matches' in call_args[0][0]
        assert 'rejected' in call_args[0][0]


class TestGetContactService:
    """Tests for get_contact_service singleton."""
    
    def test_get_contact_service_returns_same_instance(self):
        """Test that get_contact_service returns singleton."""
        import viewer.contacts.service as service_module
        service_module._contact_service = None  # Reset
        
        service1 = get_contact_service()
        service2 = get_contact_service()
        
        assert service1 is service2
    
    def test_get_contact_service_returns_contact_service(self):
        """Test that get_contact_service returns ContactService instance."""
        service = get_contact_service()
        
        assert isinstance(service, ContactService)

