"""Processor registration and export detection."""

from pathlib import Path
from typing import Optional
import logging

from .base import Processor
from .types import ExportInfo
from viewer.db.enums import Platform

logger = logging.getLogger(__name__)


class ProcessorRegistry:
    """
    Registry of available processors.
    
    Handles processor registration and export auto-detection.
    """
    
    def __init__(self):
        self._processors: dict[Platform, Processor] = {}
    
    def register(self, platform: Platform, processor: Processor) -> None:
        """
        Register a processor for a platform.
        
        Args:
            platform: Platform this processor handles
            processor: Processor implementation
        """
        self._processors[platform] = processor
        logger.info(f"Registered processor for {platform.value}: {processor.platform_name}")
    
    def get(self, platform: Platform) -> Optional[Processor]:
        """
        Get processor for a platform.
        
        Args:
            platform: Platform to get processor for
            
        Returns:
            Processor if registered, None otherwise
        """
        return self._processors.get(platform)
    
    def detect_export(self, path: Path) -> Optional[ExportInfo]:
        """
        Auto-detect which processor can handle an export.
        
        Args:
            path: Path to potential export directory
            
        Returns:
            ExportInfo if a processor matched, None otherwise
        """
        if not path.is_dir():
            return None
        
        best_match: Optional[tuple[Processor, float, Platform]] = None
        
        for platform, processor in self._processors.items():
            try:
                can_handle, confidence = processor.detect(path)
                if can_handle and confidence > 0.5:
                    if best_match is None or confidence > best_match[1]:
                        best_match = (processor, confidence, platform)
            except Exception as e:
                logger.warning(f"Processor {processor.platform_name} failed detection on {path}: {e}")
        
        if best_match is None:
            return None
        
        processor, confidence, best_platform = best_match
        
        # Neither is needed to import, so failing at one must not hide the export
        estimated_messages = 0
        me_identity = None
        try:
            estimated_messages = processor.estimate_count(path)
        except Exception as e:
            logger.warning(f"Could not estimate message count of {path}: {e}")
        try:
            me_identity = processor.get_me_identity(path)
        except Exception as e:
            logger.warning(f"Could not determine account owner of {path}: {e}")
        
        return ExportInfo(
            path=path,
            platform=best_platform,
            confidence=confidence,
            estimated_messages=estimated_messages,
            me_identity=me_identity,
        )
    
    def scan_import_directory(self, import_root: Path) -> list[ExportInfo]:
        """
        Scan the import directory for all valid exports.
        
        Expected structure:
        import/
        ├── imessage/
        │   └── export1/
        ├── instagram/
        │   └── export1/
        └── ...
        
        Args:
            import_root: Path to import/ directory
            
        Returns:
            List of detected exports, sorted by platform then path name
        """
        exports: list[ExportInfo] = []
        
        if not import_root.exists():
            logger.warning(f"Import directory does not exist: {import_root}")
            return exports
        
        # Scan each platform subdirectory
        for platform_dir in sorted(import_root.iterdir()):
            if not platform_dir.is_dir():
                continue
            if platform_dir.name.startswith('.'):
                continue
            
            # Scan each export within the platform directory
            for export_dir in sorted(platform_dir.iterdir()):
                if not export_dir.is_dir():
                    continue
                if export_dir.name.startswith('.'):
                    continue
                
                # Detect the export
                export_info = self.detect_export(export_dir)
                if export_info:
                    exports.append(export_info)
                    logger.info(
                        f"Detected {export_info.platform.value} export: {export_dir.name} "
                        f"(~{export_info.estimated_messages:,} messages)"
                    )
                else:
                    logger.warning(f"Could not identify export type: {export_dir}")
        
        # Sort: by platform, then by folder name (which typically includes date)
        exports.sort(key=lambda e: (e.platform.value, e.path.name))
        
        return exports


# Global registry instance
_registry = ProcessorRegistry()


def get_registry() -> ProcessorRegistry:
    """Get the global processor registry."""
    return _registry


def register_processor(platform: Platform, processor: Processor) -> None:
    """
    Register a processor with the global registry.
    
    Args:
        platform: Platform this processor handles
        processor: Processor implementation
    """
    _registry.register(platform, processor)

