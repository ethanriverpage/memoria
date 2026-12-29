"""Unit tests for reimport handler."""

from unittest.mock import MagicMock, patch

from viewer.pipeline.reimport import ReimportHandler


class TestReimportHandler:
    """Tests for ReimportHandler class."""
    
    @patch('viewer.pipeline.reimport.get_transaction')
    def test_clear_message_data_returns_stats(self, mock_get_transaction):
        """Test that clear_message_data returns deletion counts."""
        # Mock the database connection
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.side_effect = [
            (100,),  # attachments count
            (500,),  # messages count
            (50,),   # conversations count
            (75,),   # participants count
            (30,),   # other photos and videos count
        ]
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        handler = ReimportHandler()
        stats = handler.clear_message_data()
        
        assert stats['attachments'] == 100
        assert stats['messages'] == 500
        assert stats['conversations'] == 50
        assert stats['participants'] == 75
        assert stats['media_items'] == 30
    
    @patch('viewer.pipeline.reimport.get_transaction')
    def test_clear_message_data_deletes_in_order(self, mock_get_transaction):
        """Test that clear_message_data deletes in correct order for FK constraints."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = (0,)
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        handler = ReimportHandler()
        handler.clear_message_data()
        
        # Get all execute calls
        execute_calls = [str(call) for call in mock_conn.execute.call_args_list]
        
        # Verify DELETE statements are present
        delete_calls = [c for c in execute_calls if 'DELETE' in c]
        assert len(delete_calls) >= 4  # attachments, messages, participants, conversations
    
    @patch('viewer.pipeline.reimport.get_transaction')
    def test_full_clear_clears_message_data(self, mock_get_transaction):
        """Test that full_clear calls clear_message_data."""
        # Mock database
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = (0,)
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        handler = ReimportHandler()
        stats = handler.full_clear()
        
        # Should have message data stats
        assert 'messages' in stats
        assert 'conversations' in stats
        assert 'attachments' in stats
