"""Media processor - process attachment files during import."""

import logging
import mimetypes

import xxhash
from pathlib import Path
from typing import Optional

from common.files.letter_case import find_file
from viewer.db import Attachment, get_connection, get_transaction
from viewer.db.enums import Platform
from viewer.processors.types import AttachmentRef

logger = logging.getLogger(__name__)


class MediaProcessor:
    """
    Processes attachment files during import.
    
    Responsibilities:
    - Record the source path of attachments (files remain in export directory)
    - Extract metadata (dimensions, duration, checksum)
    - Track missing files
    """
    
    def __init__(self):
        """Initialize media processor."""
        pass
    
    def reset_used_files(self) -> None:
        """Reset state. No-op since we no longer track used files."""
        pass
    
    def process(
        self,
        ref: AttachmentRef,
        platform: Platform,
        conversation_id: str,
    ) -> Attachment:
        """
        Process an attachment reference.
        
        Records the source path and extracts metadata.
        Files remain in their original export location.
        
        Args:
            ref: Attachment reference from processor
            platform: Source platform
            conversation_id: Conversation this attachment belongs to
            
        Returns:
            Attachment model ready for database insertion
        """
        attachment = Attachment(
            message_id="",  # Will be set by message_writer
            original_filename=ref.original_filename,
            mime_type=ref.mime_type or mimetypes.guess_type(ref.original_filename)[0],
        )
        
        # Check if source exists
        if not ref.exists():
            logger.warning(f"Missing attachment: {ref.source_path}")
            attachment.is_missing = True
            # Still store the path even if missing - might be found later
            attachment.source_path = str(ref.source_path.absolute())
            return attachment
        
        # Store absolute path to source file
        source_path = ref.source_path.absolute()
        attachment.source_path = str(source_path)
        attachment.size_bytes = source_path.stat().st_size
        
        # Calculate checksum
        attachment.checksum = self.checksum(source_path)
        
        # Media metadata (dimensions, duration) skipped for import speed
        # Can be populated on-demand when viewing attachments
        
        return attachment
    
    def recheck_missing(self) -> int:
        """Look again for the attachments that were not found when they were imported.

        Messages that are there already are not imported again, so their attachments
        would stay missing even if the files can be found now.

        Returns:
            Number of attachments that were found. The caller commits.
        """
        found = 0
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, source_path FROM attachments"
                " WHERE is_missing AND source_path IS NOT NULL"
            ).fetchall()
            for row in rows:
                path = find_file(Path(row["source_path"]))
                if path is None or not path.is_file():
                    continue
                try:
                    size, checksum = path.stat().st_size, self.checksum(path)
                except OSError:
                    continue  # It can't be shown either
                conn.execute(
                    "UPDATE attachments SET source_path = ?, size_bytes = ?,"
                    " checksum = ?, is_missing = FALSE WHERE id = ?",
                    (str(path), size, checksum, row["id"]),
                )
                found += 1
        if found:
            logger.info("Found %d attachments that were missing", found)
        return found

    def fill_missing(self, message_id: str, refs: list[AttachmentRef]) -> None:
        """Use the files of another export for a message that was imported without them.

        Files are matched by name. Several can have the same one, so also by position.
        """
        if not any(ref.exists() for ref in refs):
            return
        files: dict[str, list[AttachmentRef]] = {}
        for ref in refs:
            files.setdefault(ref.original_filename, []).append(ref)
        with get_transaction() as conn:
            rows = conn.execute(
                "SELECT id, original_filename, is_missing FROM attachments"
                " WHERE message_id = ? ORDER BY rowid",
                (message_id,),
            ).fetchall()
            for row in rows:
                same_name = files.get(row["original_filename"])
                ref = same_name.pop(0) if same_name else None
                if ref is None or not row["is_missing"] or not ref.exists():
                    continue
                path = ref.source_path.absolute()
                conn.execute(
                    "UPDATE attachments SET source_path = ?, size_bytes = ?,"
                    " checksum = ?, is_missing = FALSE WHERE id = ?",
                    (str(path), path.stat().st_size, self.checksum(path), row["id"]),
                )

    def checksum(self, path: Path) -> str:
        """
        Calculate xxhash64 checksum of a file.
        
        Uses xxhash for speed (~10-20x faster than SHA256).
        Not cryptographically secure, but sufficient for
        duplicate detection and integrity verification.
        
        Args:
            path: Path to file
            
        Returns:
            Hex digest of xxhash64 hash
        """
        hasher = xxhash.xxh64()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                hasher.update(chunk)
        return hasher.hexdigest()
    
    def _get_image_dimensions(self, path: Path) -> tuple[Optional[int], Optional[int]]:
        """
        Get image dimensions using PIL.
        
        Args:
            path: Path to image file
            
        Returns:
            Tuple of (width, height) or (None, None) if unavailable
        """
        try:
            from PIL import Image
            with Image.open(path) as img:
                return img.width, img.height
        except ImportError:
            logger.debug("PIL not available for image dimensions")
            return None, None
        except Exception as e:
            logger.debug(f"Could not get image dimensions for {path}: {e}")
            return None, None
    
    def _get_video_dimensions(self, path: Path) -> Optional[tuple[int, int]]:
        """
        Get video dimensions using ffprobe if available.
        
        Args:
            path: Path to video file
            
        Returns:
            Tuple of (width, height) or None if unavailable
        """
        try:
            import subprocess
            result = subprocess.run(
                [
                    'ffprobe', '-v', 'error',
                    '-select_streams', 'v:0',
                    '-show_entries', 'stream=width,height',
                    '-of', 'csv=s=x:p=0',
                    str(path)
                ],
                capture_output=True,
                text=True,
                timeout=5
            )
            if result.returncode == 0 and 'x' in result.stdout:
                w, h = result.stdout.strip().split('x')
                return int(w), int(h)
        except FileNotFoundError:
            logger.debug("ffprobe not available for video dimensions")
        except Exception as e:
            logger.debug(f"Could not get video dimensions for {path}: {e}")
        return None
    
    def _get_video_duration(self, path: Path) -> Optional[int]:
        """
        Get video duration in milliseconds using ffprobe.
        
        Args:
            path: Path to video file
            
        Returns:
            Duration in milliseconds or None if unavailable
        """
        try:
            import subprocess
            result = subprocess.run(
                [
                    'ffprobe', '-v', 'error',
                    '-show_entries', 'format=duration',
                    '-of', 'default=noprint_wrappers=1:nokey=1',
                    str(path)
                ],
                capture_output=True,
                text=True,
                timeout=5
            )
            if result.returncode == 0 and result.stdout.strip():
                return int(float(result.stdout.strip()) * 1000)
        except FileNotFoundError:
            logger.debug("ffprobe not available for video duration")
        except Exception as e:
            logger.debug(f"Could not get video duration for {path}: {e}")
        return None
    
    def _get_audio_duration(self, path: Path) -> Optional[int]:
        """
        Get audio duration in milliseconds.
        
        Args:
            path: Path to audio file
            
        Returns:
            Duration in milliseconds or None if unavailable
        """
        # ffprobe works for audio too
        return self._get_video_duration(path)
