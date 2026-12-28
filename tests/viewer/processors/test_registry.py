"""Tests for processor registry."""

from pathlib import Path
import tempfile

from viewer.processors.registry import ProcessorRegistry, get_registry, register_processor
from viewer.processors.types import ExportInfo
from viewer.db.enums import Platform


class MockProcessor:
    """Mock processor for testing."""
    
    def __init__(self, platform_name: str = "mock"):
        self.platform_name = platform_name
        self._detect_result = (True, 0.9)
        self._estimate = 100
        self._me_identity = None
    
    def detect(self, path: Path) -> tuple[bool, float]:
        return self._detect_result
    
    def estimate_count(self, path: Path) -> int:
        return self._estimate
    
    def get_me_identity(self, path: Path):
        return self._me_identity
    
    def extract(self, path: Path):
        return iter([])


class TestProcessorRegistry:
    """Tests for ProcessorRegistry."""
    
    def test_registry_register_and_get(self):
        """Test registering and retrieving a processor."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        
        registry.register(Platform.IMESSAGE, mock_processor)
        retrieved = registry.get(Platform.IMESSAGE)
        
        assert retrieved is mock_processor
    
    def test_registry_get_unregistered_returns_none(self):
        """Test getting unregistered processor returns None."""
        registry = ProcessorRegistry()
        
        result = registry.get(Platform.INSTAGRAM)
        
        assert result is None
    
    def test_registry_get_returns_processor_instance(self):
        """Test that get returns a processor with detect method."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        registry.register(Platform.IMESSAGE, mock_processor)
        
        retrieved = registry.get(Platform.IMESSAGE)
        
        assert hasattr(retrieved, 'detect')
    
    def test_detect_export_returns_export_info(self):
        """Test detect_export returns ExportInfo for valid export."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        mock_processor._detect_result = (True, 0.95)
        mock_processor._estimate = 500
        registry.register(Platform.IMESSAGE, mock_processor)
        
        with tempfile.TemporaryDirectory() as tmpdir:
            export_path = Path(tmpdir)
            result = registry.detect_export(export_path)
            
            assert result is not None
            assert isinstance(result, ExportInfo)
            assert result.platform == Platform.IMESSAGE
            assert result.confidence == 0.95
            assert result.estimated_messages == 500
    
    def test_detect_export_returns_none_for_no_match(self):
        """Test detect_export returns None when no processor matches."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        mock_processor._detect_result = (False, 0.0)
        registry.register(Platform.IMESSAGE, mock_processor)
        
        with tempfile.TemporaryDirectory() as tmpdir:
            result = registry.detect_export(Path(tmpdir))
            
            assert result is None
    
    def test_detect_export_returns_none_for_file(self):
        """Test detect_export returns None for files (not directories)."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        registry.register(Platform.IMESSAGE, mock_processor)
        
        with tempfile.NamedTemporaryFile() as f:
            result = registry.detect_export(Path(f.name))
            
            assert result is None
    
    def test_detect_export_chooses_highest_confidence(self):
        """Test detect_export chooses processor with highest confidence."""
        registry = ProcessorRegistry()
        
        low_conf = MockProcessor("low")
        low_conf._detect_result = (True, 0.6)
        
        high_conf = MockProcessor("high")
        high_conf._detect_result = (True, 0.95)
        
        registry.register(Platform.IMESSAGE, low_conf)
        registry.register(Platform.INSTAGRAM, high_conf)
        
        with tempfile.TemporaryDirectory() as tmpdir:
            result = registry.detect_export(Path(tmpdir))
            
            assert result.platform == Platform.INSTAGRAM
            assert result.confidence == 0.95
    
    def test_scan_import_directory_empty_when_no_exports(self):
        """Test scan returns empty list for directory without exports."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        mock_processor._detect_result = (False, 0.0)
        registry.register(Platform.IMESSAGE, mock_processor)
        
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create structure: import/platform/export
            platform_dir = Path(tmpdir) / "imessage"
            platform_dir.mkdir()
            export_dir = platform_dir / "export1"
            export_dir.mkdir()
            
            result = registry.scan_import_directory(Path(tmpdir))
            
            assert result == []
    
    def test_scan_import_directory_finds_exports(self):
        """Test scan finds valid exports in directory structure."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        mock_processor._detect_result = (True, 0.9)
        mock_processor._estimate = 250
        registry.register(Platform.IMESSAGE, mock_processor)
        
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create structure: import/platform/export
            platform_dir = Path(tmpdir) / "imessage"
            platform_dir.mkdir()
            export_dir = platform_dir / "export1"
            export_dir.mkdir()
            
            result = registry.scan_import_directory(Path(tmpdir))
            
            assert len(result) >= 1
            assert result[0].estimated_messages == 250
    
    def test_scan_skips_hidden_directories(self):
        """Test scan skips directories starting with dot."""
        registry = ProcessorRegistry()
        mock_processor = MockProcessor()
        mock_processor._detect_result = (True, 0.9)
        registry.register(Platform.IMESSAGE, mock_processor)
        
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create hidden directory
            platform_dir = Path(tmpdir) / ".hidden"
            platform_dir.mkdir()
            export_dir = platform_dir / "export1"
            export_dir.mkdir()
            
            result = registry.scan_import_directory(Path(tmpdir))
            
            assert len(result) == 0


class TestGetRegistry:
    """Tests for global registry access."""
    
    def test_get_registry_returns_processor_registry(self):
        """Test that get_registry returns a ProcessorRegistry."""
        registry = get_registry()
        
        assert isinstance(registry, ProcessorRegistry)
    
    def test_get_registry_returns_same_instance(self):
        """Test that get_registry returns the same instance."""
        registry1 = get_registry()
        registry2 = get_registry()
        
        assert registry1 is registry2


class TestRegisterProcessor:
    """Tests for register_processor function."""
    
    def test_register_processor_adds_to_registry(self, monkeypatch):
        """Test that register_processor adds to global registry."""
        mock_processor = MockProcessor()
        # Other tests need the real processors
        monkeypatch.setattr(get_registry(), "_processors", {})
        
        # Register to global registry
        register_processor(Platform.SNAPCHAT, mock_processor)
        
        # Verify it's in the global registry
        registry = get_registry()
        retrieved = registry.get(Platform.SNAPCHAT)
        
        assert retrieved is mock_processor
