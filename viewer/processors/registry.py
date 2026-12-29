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
        matches = self._detect_platforms(path)
        # The first one if several are equally good
        best_match = max(matches, key=lambda match: match[1], default=None)
        return self._describe(path, *best_match) if best_match else None
    
    def detect_exports(self, path: Path) -> list[ExportInfo]:
        """
        Find everything that an export has.
        
        One folder can have several platforms, such as Google Chat, Google Voice and
        Google Photos in one from Google. Each of them is listed.
        """
        return [self._describe(path, *match) for match in self._detect_platforms(path)]
    
    @staticmethod
    def _describe(
        path: Path, processor: Processor, confidence: float, platform: Platform
    ) -> ExportInfo:
        """Look into an export, as far as that is possible."""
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
            platform=platform,
            confidence=confidence,
            estimated_messages=estimated_messages,
            me_identity=me_identity,
        )
    
    def _detect_platforms(self, path: Path) -> list[tuple[Processor, float, Platform]]:
        """Find the processors for an export, with their confidence and platform."""
        if not path.is_dir():
            return []
        
        matches: list[tuple[Processor, float, Platform]] = []
        
        for platform, processor in self._processors.items():
            try:
                can_handle, confidence = processor.detect(path)
                if can_handle and confidence > 0.5:
                    matches.append((processor, confidence, platform))
            except Exception as e:
                logger.warning(f"Processor {processor.platform_name} failed detection on {path}: {e}")
        
        return matches
    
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
            listed once per platform that it has, also if there are links to it
        """
        if not import_root.exists():
            logger.warning(f"Import directory does not exist: {import_root}")
            return []
        
        exports: dict[tuple[Path, Platform], ExportInfo] = {}
        for folder in self._list_folders(import_root):
            for export_info in self._scan_folder(folder, only):
                key = (export_info.path.resolve(), export_info.platform)
                exports.setdefault(key, export_info)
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
        platforms = {
            path: {platform for _, _, platform in self._detect_platforms(path)}
            for path in self._list_folders(folder)
        }
        inside = [path for path, found in platforms.items() if found]
        own = {platform for _, _, platform in self._detect_platforms(folder)}
        nested = [platform for path in inside for platform in platforms[path]]
        # Such as messages/ and memories/ of one export from Snapchat
        are_parts = len(inside) < 2 or (
            len(nested) == len(set(nested)) and own.issuperset(nested)
        )
        is_sorted = (
            bool(inside) and self._is_platform_folder(folder) and own == set(nested)
        )
        if own and are_parts and not is_sorted:
            inside = [folder]
        if only is not None:
            inside = [path for path in inside if str(path) in only]
        return [info for path in inside for info in self.detect_exports(path)]
    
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

