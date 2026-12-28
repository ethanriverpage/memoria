"""Unit tests for import history manager."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from viewer.db import ImportLog
from viewer.db.enums import ImportStatus
from viewer.pipeline.history import ImportHistoryManager


class TestImportHistoryManager:
    """Tests for ImportHistoryManager class."""
    
    @patch('viewer.pipeline.history.get_transaction')
    def test_create_log_returns_new_import_log(self, mock_get_transaction):
        """Test that create_log returns a new ImportLog with generated ID."""
        mock_conn = MagicMock()
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        manager = ImportHistoryManager()
        log = manager.create_log()
        
        assert log.id is not None
        assert len(log.id) == 36  # UUID format
        mock_conn.execute.assert_called_once()
    
    @patch('viewer.pipeline.history.get_transaction')
    def test_update_log_writes_all_fields(self, mock_get_transaction):
        """Test that update_log writes all ImportLog fields."""
        mock_conn = MagicMock()
        mock_get_transaction.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_transaction.return_value.__exit__ = MagicMock(return_value=False)
        
        log = ImportLog()
        log.status = ImportStatus.COMPLETED
        log.completed_at = datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
        log.export_paths = ["/path/to/export1", "/path/to/export2"]
        log.messages_added = 1000
        log.messages_skipped = 50
        log.messages_failed = 5
        log.contacts_created = 10
        log.contacts_merged = 2
        log.error_message = None
        
        manager = ImportHistoryManager()
        manager.update_log(log)
        
        # Verify execute was called with UPDATE
        call_args = mock_conn.execute.call_args
        assert 'UPDATE import_log' in call_args[0][0]
        
        # Verify all stats are in the call
        params = call_args[0][1]
        assert 1000 in params  # messages_added
        assert 50 in params    # messages_skipped
        assert 5 in params     # messages_failed
    
    @patch('viewer.pipeline.history.get_connection')
    def test_get_current_returns_running_import(self, mock_get_connection):
        """Test that get_current returns the running import."""
        mock_conn = MagicMock()
        mock_row = {
            'id': 'test-uuid-123',
            'started_at': '2024-01-15T12:00:00',
            'completed_at': None,
            'status': 'running',
            'export_paths': '[]',
            'messages_added': 100,
            'messages_skipped': 10,
            'messages_failed': 0,
            'contacts_created': 5,
            'contacts_merged': 1,
            'error_message': None,
        }
        mock_conn.execute.return_value.fetchone.return_value = mock_row
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        manager = ImportHistoryManager()
        log = manager.get_current()
        
        assert log is not None
        assert log.id == 'test-uuid-123'
        assert log.status == ImportStatus.RUNNING
    
    @patch('viewer.pipeline.history.get_connection')
    def test_get_current_returns_none_when_no_running(self, mock_get_connection):
        """Test that get_current returns None when no import is running."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        manager = ImportHistoryManager()
        log = manager.get_current()
        
        assert log is None
    
    @patch('viewer.pipeline.history.get_connection')
    def test_get_history_returns_ordered_list(self, mock_get_connection):
        """Test that get_history returns imports ordered by started_at DESC."""
        mock_conn = MagicMock()
        mock_rows = [
            {
                'id': 'import-2',
                'started_at': '2024-01-16T12:00:00',
                'completed_at': '2024-01-16T12:30:00',
                'status': 'completed',
                'export_paths': '[]',
                'messages_added': 200,
                'messages_skipped': 20,
                'messages_failed': 0,
                'contacts_created': 10,
                'contacts_merged': 2,
                'error_message': None,
            },
            {
                'id': 'import-1',
                'started_at': '2024-01-15T12:00:00',
                'completed_at': '2024-01-15T12:30:00',
                'status': 'completed',
                'export_paths': '[]',
                'messages_added': 100,
                'messages_skipped': 10,
                'messages_failed': 0,
                'contacts_created': 5,
                'contacts_merged': 1,
                'error_message': None,
            },
        ]
        mock_conn.execute.return_value.fetchall.return_value = mock_rows
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        manager = ImportHistoryManager()
        history = manager.get_history(limit=10)
        
        assert len(history) == 2
        assert history[0].id == 'import-2'  # Most recent first
        assert history[1].id == 'import-1'
    
    @patch('viewer.pipeline.history.get_connection')
    def test_get_log_returns_specific_import(self, mock_get_connection):
        """Test that get_log returns a specific import by ID."""
        mock_conn = MagicMock()
        mock_row = {
            'id': 'specific-import-id',
            'started_at': '2024-01-15T12:00:00',
            'completed_at': '2024-01-15T12:30:00',
            'status': 'completed',
            'export_paths': '["/export/path1"]',
            'messages_added': 500,
            'messages_skipped': 25,
            'messages_failed': 2,
            'contacts_created': 15,
            'contacts_merged': 3,
            'error_message': None,
        }
        mock_conn.execute.return_value.fetchone.return_value = mock_row
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        manager = ImportHistoryManager()
        log = manager.get_log('specific-import-id')
        
        assert log is not None
        assert log.id == 'specific-import-id'
        assert log.messages_added == 500
        assert log.export_paths == ['/export/path1']
    
    @patch('viewer.pipeline.history.get_connection')
    def test_get_log_returns_none_for_unknown_id(self, mock_get_connection):
        """Test that get_log returns None for unknown ID."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)
        
        manager = ImportHistoryManager()
        log = manager.get_log('unknown-id')
        
        assert log is None
    
    def test_row_to_log_parses_all_fields(self):
        """Test that _row_to_log correctly parses all fields."""
        manager = ImportHistoryManager()
        
        row = {
            'id': 'test-id',
            'started_at': '2024-01-15T12:00:00',
            'completed_at': '2024-01-15T12:30:00',
            'status': 'failed',
            'export_paths': '["/path/a", "/path/b"]',
            'messages_added': 100,
            'messages_skipped': 10,
            'messages_failed': 5,
            'contacts_created': 3,
            'contacts_merged': 1,
            'error_message': 'Something went wrong',
        }
        
        log = manager._row_to_log(row)
        
        assert log.id == 'test-id'
        assert log.status == ImportStatus.FAILED
        assert log.export_paths == ['/path/a', '/path/b']
        assert log.messages_added == 100
        assert log.messages_skipped == 10
        assert log.messages_failed == 5
        assert log.contacts_created == 3
        assert log.contacts_merged == 1
        assert log.error_message == 'Something went wrong'
        assert log.started_at is not None
        assert log.completed_at is not None

