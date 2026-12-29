"""Snapchat processor for Memories."""

import json
import logging
from pathlib import Path
from typing import Iterator, Optional

from common.preprocess import snapchat_zips
from viewer.db.enums import Platform
from .base import BaseMediaProcessor, parse_utc
from .snapchat import unpack_zips
from .types import AttachmentRef, MISSING_TIMESTAMP, NormalizedMediaItem

logger = logging.getLogger(__name__)


class SnapchatMemoriesProcessor(BaseMediaProcessor):
    """
    Processor for Snapchat Memories.
    
    Structure:
    snapchat-username-YYYYMMDD/
    └── memories/
        ├── metadata.json
        ├── media/
        └── overlays/
    
    These may also be at the top level. Or the folder has the zips from Snapchat, which
    are unpacked into the data folder during the import. Memories are shown without
    their overlays, which are separate files.
    """
    
    @property
    def platform_name(self) -> str:
        return "Snapchat Memories"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect an export with Memories."""
        if self._find_folder(path) or snapchat_zips.has_memories(path):
            return True, 1.0
        return False, 0.0
    
    def estimate_count(self, path: Path) -> int:
        """Count the Memories."""
        folder = self._find_folder(path)
        return len(self._load(folder)) if folder else snapchat_zips.count_memories(path)
    
    def extract(self, path: Path) -> Iterator[NormalizedMediaItem]:
        """Extract the Memories."""
        folder = self._find_folder(path)
        if folder is None and snapchat_zips.has_memories(path):
            unpacked = unpack_zips(path, snapchat_zips.unpack_memories, "memories-")
            folder = self._find_folder(unpacked)
        if folder is None:
            return
        for memory in self._load(folder):
            # Only a name, so that it can't lead out of the export
            name = Path(memory["media_filename"]).name
            yield NormalizedMediaItem(
                platform=Platform.SNAPCHAT_MEMORIES,
                file=AttachmentRef(folder / "media" / name, name),
                timestamp=parse_utc(memory.get("date")) or MISSING_TIMESTAMP,
            )
    
    def _find_folder(self, path: Path) -> Optional[Path]:
        """Find the folder with metadata.json and media/."""
        for folder in (path / "memories", path):
            if (folder / "media").is_dir() and self._load(folder):
                return folder
        return None
    
    @staticmethod
    def _load(folder: Path) -> list[dict]:
        """Read the list of Memories. Output of the command line has another format."""
        try:
            data = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, list):
            return []
        return [
            item
            for item in data
            if isinstance(item, dict) and isinstance(item.get("media_filename"), str)
        ]
