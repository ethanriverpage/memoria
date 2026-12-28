"""Tests for import coordinator."""

from pathlib import Path
from unittest.mock import patch
import tempfile

from viewer.pipeline.coordinator import ImportCoordinator


class TestImportCoordinatorInit:
    """Tests for ImportCoordinator initialization."""
    
    def test_init_creates_coordinator(self):
        """Test basic initialization."""
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            
            assert coordinator is not None
            assert coordinator._cancel_requested is False


class TestImportCoordinatorRun:
    """Tests for ImportCoordinator.run method."""
    
    @patch.object(ImportCoordinator, '_run_import')
    def test_run_returns_import_log(self, mock_run_import):
        """Test that run returns an ImportLog."""
        from viewer.db.models import ImportLog
        
        mock_run_import.return_value = ImportLog()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            result = coordinator.run(dry_run=True)
            
            assert result is not None


class TestImportCoordinatorCancel:
    """Tests for ImportCoordinator.cancel method."""
    
    def test_cancel_returns_false_when_no_import(self):
        """Test cancel returns False when no import running."""
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            
            result = coordinator.cancel()
            
            assert result is False
    
    def test_is_running_false_initially(self):
        """Test is_running is False initially."""
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            
            assert coordinator.is_running is False


class TestImportCoordinatorProgress:
    """Tests for progress tracking."""
    
    def test_get_status_returns_progress(self):
        """Test that get_status returns progress info."""
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            
            status = coordinator.get_status()
            
            assert status is not None


class TestImportCoordinatorComponents:
    """Tests for coordinator components."""
    
    def test_has_identity_resolver(self):
        """Test that coordinator has identity resolver."""
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            
            assert coordinator.identity_resolver is not None
    
    def test_has_dedup_engine(self):
        """Test that coordinator has deduplication engine."""
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            
            assert coordinator.dedup_engine is not None
    
    def test_has_message_writer(self):
        """Test that coordinator has message writer."""
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = ImportCoordinator(
                import_root=Path(tmpdir),
            )
            
            assert coordinator.message_writer is not None
