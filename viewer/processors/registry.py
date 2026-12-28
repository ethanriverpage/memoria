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
        best_match = self._detect_platform(path)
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
    
    def _detect_platform(self, path: Path) -> Optional[tuple[Processor, float, Platform]]:
        """Find the best processor for an export, its confidence and its platform."""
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
        
        return best_match
    
    def scan_import_directory(
        self, import_root: Path, only: Optional[set[str]] = None
    ) -> list[ExportInfo]:
        """
        Scan the import directory for all valid exports.
        
        Exports can be direct children, as for runs, or sorted into folders:
        import/
        ├── imessage-mac-20240101/
        ├── google-alexrivera-20240101/
        ├── instagram/
        │   └── export1/
        └── ...
        
        Args:
            import_root: Path to import/ directory
            only: Paths of the exports to return. Counting the messages of others
                would take time for nothing
            
        Returns:
            List of detected exports, sorted by platform then path name. Each is
            listed once, also if there are links to it
        """
        if not import_root.exists():
            logger.warning(f"Import directory does not exist: {import_root}")
            return []
        
        exports: dict[Path, ExportInfo] = {}
        for folder in self._list_folders(import_root):
            for export_info in self._scan_folder(folder, only):
                exports.setdefault(export_info.path.resolve(), export_info)
                logger.info(
                    f"Detected {export_info.platform.value} export: {export_info.path.name} "
                    f"(~{export_info.estimated_messages:,} messages)"
                )
        
        # Sort: by platform, then by folder name (which typically includes date)
        return sorted(
            exports.values(), key=lambda e: (e.platform.value, e.path.name, str(e.path))
        )
    
    def _scan_folder(
        self, folder: Path, only: Optional[set[str]] = None
    ) -> list[ExportInfo]:
        """
        Find the exports of a folder that is one itself, or that holds some.
        
        Parts of an export can look like an export too, such as Takeout/ in one from
        Google, or messages/ in one from Snapchat. So what is in an export is only
        listed if the folder is named after a platform, or if there are several.
        """
        inside = [p for p in self._list_folders(folder) if self._detect_platform(p)]
        is_export = self._detect_platform(folder) is not None
        if is_export and len(inside) < 2 and not (inside and self._is_platform_folder(folder)):
            inside = [folder]
        if only is not None:
            inside = [path for path in inside if str(path) in only]
        return [info for info in map(self.detect_export, inside) if info]
    
    @staticmethod
    def _is_platform_folder(folder: Path) -> bool:
        """Whether a folder has the name of a platform, such as "Google Chat"."""
        name = folder.name.lower().replace(" ", "_").replace("-", "_")
        return name in {platform.value for platform in Platform} | {"google"}
    
    @staticmethod
    def _list_folders(path: Path) -> list[Path]:
        """List the visible folders in a folder. Those that can't be read are left out."""
        try:
            return sorted(
                p for p in path.iterdir() if not p.name.startswith('.') and p.is_dir()
            )
        except OSError as e:
            logger.warning(f"Could not look into {path}: {e}")
            return []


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

