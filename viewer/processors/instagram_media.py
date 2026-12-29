"""Instagram processor for posts, stories and other public media."""

import logging
import tempfile
from pathlib import Path
from typing import Iterator, Optional

from processors.instagram_public_media.preprocess import InstagramPreprocessor
from processors.instagram_public_media.preprocess_instaloader import (
    InstaloaderFormatPreprocessor,
)
from processors.instagram_public_media.processor import InstagramPublicMediaProcessor
from viewer.db.enums import Platform
from .base import BaseMediaProcessor, parse_utc
from .types import AttachmentRef, MISSING_TIMESTAMP, NormalizedMediaItem

logger = logging.getLogger(__name__)

_ALBUMS = {
    "posts": "Posts",
    "archived_posts": "Archived posts",
    "reels": "Reels",
    "stories": "Stories",
    "profile": "Profile photos",
    "other": "Other",
}


class InstagramMediaProcessor(BaseMediaProcessor):
    """
    Processor for public media in Instagram exports, and in folders from Instaloader.
    
    Structure:
    instagram-username-YYYYMMDD/
    ├── media/
    │   └── posts/, stories/ ...
    └── your_instagram_activity/media/    # Or content/, in older ones
        └── posts_1.html, stories.html ...
    """
    
    @property
    def platform_name(self) -> str:
        return "Instagram posts"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect an export with public media."""
        return (True, 1.0) if InstagramPublicMediaProcessor.detect(path) else (False, 0.0)
    
    def estimate_count(self, path: Path) -> int:
        """Count the files."""
        if self._is_instaloader(path):
            return sum(map(self._is_media, path.iterdir()))
        # The media of messages is elsewhere
        return sum(map(self._is_media, (path / "media").rglob("*")))
    
    def extract(self, path: Path) -> Iterator[NormalizedMediaItem]:
        """Extract the public media."""
        unused = Path(tempfile.gettempdir()) / "memoria-unused"
        if self._is_instaloader(path):
            yield from self._extract_instaloader(InstaloaderFormatPreprocessor(path, unused))
        else:
            yield from self._extract_official(InstagramPreprocessor(path, unused))
    
    @staticmethod
    def _is_instaloader(path: Path) -> bool:
        return not InstagramPublicMediaProcessor._detect_official_export(path)
    
    def _extract_official(
        self, reader: InstagramPreprocessor
    ) -> Iterator[NormalizedMediaItem]:
        catalog = reader.build_file_catalog()
        known = set(catalog.values())
        for name, kind in reader.find_html_files():
            for post in reader.parse_html_file(reader.html_dir / f"{name}.html", kind):
                for link in post["media_paths"]:
                    # Names can repeat in different folders
                    file = reader.export_path / link
                    if file not in known and ".." not in file.parts and file.is_file():
                        known.add(file)
                    if file not in known:
                        file = catalog.get(Path(link).name, file)
                    if ".." not in file.parts:
                        yield self._item(file, kind, post)
    
    def _extract_instaloader(
        self, reader: InstaloaderFormatPreprocessor
    ) -> Iterator[NormalizedMediaItem]:
        for entry in sorted(reader.build_file_catalog().items()):
            post = reader._process_single_post(entry)
            for name in post["media_files"]:
                yield self._item(reader.export_path / name, "posts", post)
    
    @staticmethod
    def _item(file: Path, kind: str, post: dict) -> NormalizedMediaItem:
        caption: Optional[str] = post.get("caption") or None
        return NormalizedMediaItem(
            platform=Platform.INSTAGRAM_MEDIA,
            file=AttachmentRef(file, file.name),
            timestamp=parse_utc(post.get("timestamp")) or MISSING_TIMESTAMP,
            caption=caption,
            album=_ALBUMS.get(kind, "Other"),
        )
