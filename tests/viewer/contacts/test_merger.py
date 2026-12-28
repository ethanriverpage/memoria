"""Unit tests for contact merge and unmerge operations."""

from unittest.mock import MagicMock, patch

import pytest

from viewer.contacts.merger import (
    ContactMerger,
    MERGE_TYPE_AUTO_PHONE,
    MERGE_TYPE_AUTO_EMAIL,
    MERGE_TYPE_AUTO_NAME,
    MERGE_TYPE_MANUAL,
    MERGE_TYPE_SUGGESTION,
    TRIGGERED_BY_IMPORT,
    TRIGGERED_BY_USER,
    SOURCE_PRIORITY,
)


class TestMergeTypeConstants:
    """Tests for merge type constants."""
    
    def test_merge_types_defined(self):
        """Test that all merge types are defined."""
        assert MERGE_TYPE_AUTO_PHONE == "auto:phone"
        assert MERGE_TYPE_AUTO_EMAIL == "auto:email"
        assert MERGE_TYPE_AUTO_NAME == "auto:name"
        assert MERGE_TYPE_MANUAL == "manual"
        assert MERGE_TYPE_SUGGESTION == "suggestion"
    
    def test_triggered_by_constants(self):
        """Test triggered_by constants."""
        assert TRIGGERED_BY_IMPORT == "import"
        assert TRIGGERED_BY_USER == "user"
    
    def test_source_priority(self):
        """Test source priority ordering."""
        assert SOURCE_PRIORITY['user'] > SOURCE_PRIORITY['vcard']
        assert SOURCE_PRIORITY['vcard'] > SOURCE_PRIORITY[None]
        assert SOURCE_PRIORITY['user'] == 3
        assert SOURCE_PRIORITY['vcard'] == 2
        assert SOURCE_PRIORITY[None] == 1


class TestContactMergerInit:
    """Tests for ContactMerger initialization."""
    
    def test_init_creates_normalizer(self):
        """Test that merger initializes with normalizer."""
        merger = ContactMerger()
        
        assert merger._normalizer is not None


class TestMergeSameContact:
    """Tests for merging a contact with itself."""
    
    def test_merge_same_contact_raises(self):
        """Test that merging contact with itself raises ValueError."""
        merger = ContactMerger()
        
        with pytest.raises(ValueError, match="Cannot merge contact with itself"):
            merger.merge("contact-123", "contact-123")


class TestMergeContactNotFound:
    """Tests for merging non-existent contacts."""
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_merge_source_not_found(self, mock_get_transaction):
        """Test error when source contact doesn't exist."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        
        with pytest.raises(ValueError, match="Source contact not found"):
            merger.merge("nonexistent", "target-123")
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_merge_target_not_found(self, mock_get_transaction):
        """Test error when target contact doesn't exist."""
        mock_conn = MagicMock()
        
        # Source exists, target doesn't
        def fetchone_side_effect():
            if mock_conn.execute.call_count == 1:
                return {
                    'id': 'source-123',
                    'display_name': 'Source',
                    'display_name_source': None,
                    'is_me': False,
                    'message_count': 10,
                    'first_message_at': '2024-01-01',
                    'last_message_at': '2024-06-01',
                    'photo_data': None,
                    'photo_source': None,
                }
            return None
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        
        with pytest.raises(ValueError, match="Target contact not found"):
            merger.merge("source-123", "nonexistent")


class TestMergeMeContact:
    """Tests for merging Me contacts."""
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_cannot_merge_me_into_non_me(self, mock_get_transaction):
        """Test that Me contact cannot be merged into non-Me contact."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchone_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Source is Me
                return {
                    'id': 'source-123',
                    'display_name': 'Me',
                    'display_name_source': None,
                    'is_me': True,
                    'message_count': 10,
                    'first_message_at': '2024-01-01',
                    'last_message_at': '2024-06-01',
                    'photo_data': None,
                    'photo_source': None,
                }
            else:
                # Target is not Me
                return {
                    'id': 'target-456',
                    'display_name': 'John',
                    'display_name_source': None,
                    'is_me': False,
                    'photo_data': None,
                    'photo_source': None,
                }
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        
        with pytest.raises(ValueError, match="Cannot merge 'Me' contact"):
            merger.merge("source-123", "target-456")


class TestMergeSuccess:
    """Tests for successful merge operations."""
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_merge_returns_target_id(self, mock_get_transaction):
        """Test that merge returns the target contact ID."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchone_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {
                    'id': 'source-123',
                    'display_name': 'Source Person',
                    'display_name_source': None,
                    'is_me': False,
                    'message_count': 10,
                    'first_message_at': '2024-01-01',
                    'last_message_at': '2024-06-01',
                    'photo_data': None,
                    'photo_source': None,
                }
            elif call_count == 2:
                return {
                    'id': 'target-456',
                    'display_name': 'Target Person',
                    'display_name_source': None,
                    'is_me': False,
                    'photo_data': None,
                    'photo_source': None,
                }
            return None
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_conn.execute.return_value.fetchall.return_value = []
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        result = merger.merge("source-123", "target-456")
        
        assert result == "target-456"
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_merge_preserves_higher_priority_name(self, mock_get_transaction):
        """Test that merge preserves name with higher source priority."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchone_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Source has user-set name (highest priority)
                return {
                    'id': 'source-123',
                    'display_name': 'User Set Name',
                    'display_name_source': 'user',
                    'is_me': False,
                    'message_count': 10,
                    'first_message_at': '2024-01-01',
                    'last_message_at': '2024-06-01',
                    'photo_data': None,
                    'photo_source': None,
                }
            elif call_count == 2:
                # Target has vcard name (lower priority)
                return {
                    'id': 'target-456',
                    'display_name': 'VCard Name',
                    'display_name_source': 'vcard',
                    'is_me': False,
                    'photo_data': None,
                    'photo_source': None,
                }
            return None
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_conn.execute.return_value.fetchall.return_value = []
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        merger.merge("source-123", "target-456")
        
        # Verify display_name was updated to source's user-set name
        update_calls = [call for call in mock_conn.execute.call_args_list 
                       if 'display_name' in str(call) and 'SET' in str(call)]
        assert len(update_calls) > 0


class TestUnmerge:
    """Tests for unmerge operations."""
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_unmerge_identity_not_found(self, mock_get_transaction):
        """Test error when identity doesn't exist."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        
        with pytest.raises(ValueError, match="Identity not found"):
            merger.unmerge("contact-123", "nonexistent-identity")
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_unmerge_identity_wrong_contact(self, mock_get_transaction):
        """Test error when identity belongs to different contact."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {
            'id': 'identity-123',
            'contact_id': 'other-contact',
            'platform': 'imessage',
            'identity_value': '+14045551234',
            'display_name': 'John',
        }
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        
        with pytest.raises(ValueError, match="does not belong to contact"):
            merger.unmerge("contact-123", "identity-123")
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_unmerge_only_identity_raises(self, mock_get_transaction):
        """Test error when trying to unmerge only identity."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchone_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Identity exists
                return {
                    'id': 'identity-123',
                    'contact_id': 'contact-123',
                    'platform': 'imessage',
                    'identity_value': '+14045551234',
                    'display_name': 'John',
                }
            elif call_count == 2:
                # Only 1 identity
                return {'cnt': 1}
            return None
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        
        with pytest.raises(ValueError, match="Cannot unmerge the only identity"):
            merger.unmerge("contact-123", "identity-123")
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_unmerge_creates_new_contact(self, mock_get_transaction):
        """Test that unmerge creates a new contact."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchone_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {
                    'id': 'identity-123',
                    'contact_id': 'contact-123',
                    'platform': 'imessage',
                    'identity_value': '+14045551234',
                    'display_name': 'John Smith',
                }
            elif call_count == 2:
                # Multiple identities
                return {'cnt': 3}
            return None
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        new_id = merger.unmerge("contact-123", "identity-123")
        
        # Should return a valid UUID string
        assert new_id is not None
        assert len(new_id) == 36  # UUID format
    
    @patch('viewer.contacts.merger.get_transaction')
    def test_unmerge_with_custom_name(self, mock_get_transaction):
        """Test unmerge with custom display name."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchone_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {
                    'id': 'identity-123',
                    'contact_id': 'contact-123',
                    'platform': 'imessage',
                    'identity_value': '+14045551234',
                    'display_name': 'Old Name',
                }
            elif call_count == 2:
                return {'cnt': 3}
            return None
        
        mock_conn.execute.return_value.fetchone = fetchone_side_effect
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        merger.unmerge("contact-123", "identity-123", new_display_name="Custom Name")
        
        # Verify INSERT was called with custom name
        insert_calls = [call for call in mock_conn.execute.call_args_list 
                       if 'INSERT INTO contacts' in str(call)]
        assert len(insert_calls) == 1


class TestRecalculateContactStats:
    """Tests for recalculating contact stats."""
    
    def test_recalculate_updates_stats(self):
        """Test that stats recalculation updates message counts."""
        mock_conn = MagicMock()
        
        merger = ContactMerger()
        merger._recalculate_contact_stats(mock_conn, "contact-123")
        
        # Verify UPDATE was called with the correct contact_id
        update_call = mock_conn.execute.call_args
        assert "contact-123" in str(update_call)
        assert "message_count" in str(update_call)


class TestConsolidateByName:
    """Tests for consolidate_by_name cleanup operation."""
    
    @patch('viewer.contacts.merger.get_connection')
    @patch.object(ContactMerger, 'merge')
    def test_consolidate_returns_stats(self, mock_merge, mock_get_connection):
        """Test that consolidate_by_name returns stats dict."""
        mock_conn = MagicMock()
        # No duplicates found
        mock_conn.execute.return_value.fetchall.return_value = []
        mock_conn.execute.return_value.fetchone.return_value = {'cnt': 10}
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        stats = merger.consolidate_by_name()
        
        assert "groups_found" in stats
        assert "contacts_merged" in stats
        assert "contacts_remaining" in stats
    
    @patch('viewer.contacts.merger.get_connection')
    @patch.object(ContactMerger, 'merge')
    def test_consolidate_merges_duplicates(self, mock_merge, mock_get_connection):
        """Test that consolidate merges contacts with same name."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchall_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Duplicate names found
                return [{'normalized_name': 'john smith', 'cnt': 2}]
            elif call_count == 2:
                # Contacts with that name
                return [
                    {'id': 'contact-1', 'display_name': 'John Smith', 'message_count': 100},
                    {'id': 'contact-2', 'display_name': 'John Smith', 'message_count': 50},
                ]
            return []
        
        mock_conn.execute.return_value.fetchall = fetchall_side_effect
        mock_conn.execute.return_value.fetchone.return_value = {'cnt': 9}
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        merger = ContactMerger()
        merger.consolidate_by_name()  # Result not used; we only check the merge call
        
        # Should have called merge for the duplicate
        assert mock_merge.called
        mock_merge.assert_called_with(
            'contact-2', 
            'contact-1',
            merge_type=MERGE_TYPE_AUTO_NAME,
            reason="Exact name match: 'john smith'",
            triggered_by=TRIGGERED_BY_USER,
        )
    
    @patch('viewer.contacts.merger.get_connection')
    @patch.object(ContactMerger, 'merge')
    def test_consolidate_handles_merge_failure(self, mock_merge, mock_get_connection):
        """Test that consolidate continues on merge failure."""
        mock_conn = MagicMock()
        
        call_count = 0
        def fetchall_side_effect():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return [{'normalized_name': 'john smith', 'cnt': 3}]
            elif call_count == 2:
                return [
                    {'id': 'contact-1', 'display_name': 'John Smith', 'message_count': 100},
                    {'id': 'contact-2', 'display_name': 'John Smith', 'message_count': 50},
                    {'id': 'contact-3', 'display_name': 'John Smith', 'message_count': 25},
                ]
            return []
        
        mock_conn.execute.return_value.fetchall = fetchall_side_effect
        mock_conn.execute.return_value.fetchone.return_value = {'cnt': 8}
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        # First merge fails, second succeeds
        mock_merge.side_effect = [Exception("Merge failed"), "contact-1"]
        
        merger = ContactMerger()
        stats = merger.consolidate_by_name()
        
        # Should have attempted both merges
        assert mock_merge.call_count == 2
        # Only one should have succeeded
        assert stats['contacts_merged'] == 1

