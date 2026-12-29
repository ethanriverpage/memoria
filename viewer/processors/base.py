"""Base processor protocol and abstract class."""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional, Protocol, Union, runtime_checkable

from common.files.types import ALL_MEDIA_EXTENSIONS
from common.text.parse import parse_timestamp_flexible
from viewer.contacts.normalizer import get_normalizer
from viewer.db.enums import IdentityType

from .types import (
    NormalizedMessage,
    NormalizedConversation,
    NormalizedMediaItem,
    MeIdentity,
)


def parse_utc(text: Optional[str]) -> Optional[datetime]:
    """Parse a time in a common format, which is in UTC unless it says otherwise."""
    found = parse_timestamp_flexible(text) if text else None
    if found is None:
        return None
    if found.tzinfo is None:
        return found.replace(tzinfo=timezone.utc)
    return found.astimezone(timezone.utc)


@runtime_checkable
class Processor(Protocol):
    """Interface for platform processors: detect, extract, identify owner, estimate count."""
    
    @property
    def platform_name(self) -> str:
        """Human-readable platform name."""
        ...
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Check if processor can handle export. Returns (can_handle, confidence 0.0-1.0)."""
        ...
    
    def extract(
        self, 
        path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract data from export. Yields conversations first, then messages (generator for memory efficiency)."""
        ...
    
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Extract export owner's identity. Returns MeIdentity if determinable, None if ambiguous."""
        ...
    
    def estimate_count(self, path: Path) -> int:
        """Quick estimate of message count for progress (fast: count files/metadata, don't parse all messages)."""
        ...


class BaseProcessor(ABC):
    """Abstract base class providing common functionality for processors."""
    
    @property
    @abstractmethod
    def platform_name(self) -> str:
        """Human-readable platform name."""
        pass
    
    @abstractmethod
    def detect(self, path: Path) -> tuple[bool, float]:
        """Check if this processor handles the given export."""
        pass
    
    @abstractmethod
    def extract(
        self, 
        path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract normalized records from the export."""
        pass
    
    @abstractmethod
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Get the export owner's identity."""
        pass
    
    @abstractmethod
    def estimate_count(self, path: Path) -> int:
        """Estimate message count."""
        pass
    
    # Common utilities - delegate to IdentityNormalizer for consistency
    
    def _normalize_phone(self, phone: str) -> str:
        """Normalize phone number to E.164 format (e.g., +14045551234).
        
        Delegates to IdentityNormalizer for robust parsing with phonenumbers library.
        """
        normalizer = get_normalizer()
        normalized, _ = normalizer.normalize(phone, IdentityType.PHONE)
        return normalized
    
    def _normalize_email(self, email: str) -> str:
        """Normalize email to lowercase and trim.
        
        Delegates to IdentityNormalizer for Gmail dot-insensitivity and + alias handling.
        """
        normalizer = get_normalizer()
        normalized, _ = normalizer.normalize(email, IdentityType.EMAIL)
        return normalized
    
    def _normalize_username(self, username: str) -> str:
        """Normalize username: lowercase, strip @, remove invisible Unicode characters.
        
        Delegates to IdentityNormalizer which handles invisible Unicode characters
        (LTR/RTL marks, zero-width chars, etc.) that can appear in data exports.
        Also strips emoji variation selectors from ends for backward compatibility.
        """
        normalizer = get_normalizer()
        normalized, _ = normalizer.normalize(username, IdentityType.USERNAME)
        
        # Additionally strip emoji variation selectors from ends for backward compatibility
        # These are Mn (Nonspacing Mark) category, not handled by IdentityNormalizer
        variation_selectors = '\ufe0f\ufe0e'
        normalized = normalized.strip(variation_selectors)
        
        return normalized
    
    def _guess_mime_type(self, path: Path) -> Optional[str]:
        """Guess MIME type from file extension."""
        ext = path.suffix.lower()
        mime_map = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".mp4": "video/mp4",
            ".mov": "video/quicktime",
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
        }
        return mime_map.get(ext)


class BaseMediaProcessor(BaseProcessor):
    """Base class for exports with photos and videos that don't belong to messages."""
    
    @abstractmethod
    def extract(self, path: Path) -> Iterator[NormalizedMediaItem]:
        """Extract the photos and videos. Their files can be missing."""
        pass
    
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Nobody sent these, so it doesn't matter who the owner is."""
        return None
    
    @staticmethod
    def _is_media(path: Path) -> bool:
        return (
            path.suffix.lower() in ALL_MEDIA_EXTENSIONS and not path.name.startswith(".")
        )
