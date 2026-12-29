"""Google Photos processor for Google Takeout exports."""

import logging
import tempfile
from pathlib import Path
from typing import Iterator

from common.detection import find_google_path
from processors.google_photos.preprocess import GooglePhotosPreprocessor
from viewer.db.enums import Platform
from .base import BaseMediaProcessor, parse_utc
from .types import AttachmentRef, MISSING_TIMESTAMP, NormalizedMediaItem

logger = logging.getLogger(__name__)


class GooglePhotosProcessor(BaseMediaProcessor):
    """
    Processor for Google Photos exports from Google Takeout.
    
    Structure, which may also be inside a Takeout/ folder:
    Google Photos/
    └── {album, or "Photos from YYYY"}/
        ├── metadata.json
        ├── IMG_0001.JPG
        └── IMG_0001.JPG.supplemental-metadata.json
    """
    
    @property
    def platform_name(self) -> str:
        return "Google Photos"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect a Google Photos export that has albums."""
        photos = find_google_path(path, "Google Photos")
        if photos.is_dir() and any(p.is_dir() for p in photos.iterdir()):
            return True, 1.0
        return False, 0.0
    
    def estimate_count(self, path: Path) -> int:
        """Count the files, including copies in several albums."""
        return sum(
            self._is_media(file)
            for _, folder in self._make_reader(path).scan_albums()
            for file in folder.iterdir()
        )
    
    def extract(self, path: Path) -> Iterator[NormalizedMediaItem]:
        """Extract from a Google Photos export."""
        reader = self._make_reader(path)
        for name, folder in reader.scan_albums():
            catalog = reader.build_album_catalog(folder)
            described = catalog.get("album_metadata")
            album = described and reader.parse_album_metadata(described)
            title = (album or {}).get("title") or name
            for filename, file in sorted(catalog["media"].items()):
                sidecar = reader.find_metadata_for_media(filename, catalog)
                metadata = (sidecar and reader.parse_media_metadata(sidecar)) or {}
                yield NormalizedMediaItem(
                    platform=Platform.GOOGLE_PHOTOS,
                    file=AttachmentRef(file, metadata.get("title") or filename),
                    timestamp=(
                        parse_utc(metadata.get("capture_timestamp")) or MISSING_TIMESTAMP
                    ),
                    caption=metadata.get("description") or None,
                    album=title,
                )
            reader.log_entries.clear()  # One per file, which nobody reads here
    
    @staticmethod
    def _make_reader(path: Path) -> GooglePhotosPreprocessor:
        """Return what reads albums on the command line. It writes nothing."""
        return GooglePhotosPreprocessor(path, Path(tempfile.gettempdir()) / "memoria-unused")
