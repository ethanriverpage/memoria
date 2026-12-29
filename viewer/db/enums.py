"""Enums for database entities."""

from enum import Enum


class Platform(str, Enum):
    """Supported messaging platforms."""
    IMESSAGE = "imessage"
    GOOGLE_CHAT = "google_chat"
    INSTAGRAM = "instagram"
    SNAPCHAT = "snapchat"
    DISCORD = "discord"
    GOOGLE_VOICE = "google_voice"
    VCARD = "vcard"  # For contacts imported from vCard files
    
    # Only photos and videos, which don't belong to a message
    GOOGLE_PHOTOS = "google_photos"
    SNAPCHAT_MEMORIES = "snapchat_memories"
    INSTAGRAM_MEDIA = "instagram_media"  # Posts, stories and other public media


# The platforms that have photos and videos instead of messages
MEDIA_PLATFORMS = frozenset(
    {Platform.GOOGLE_PHOTOS, Platform.SNAPCHAT_MEMORIES, Platform.INSTAGRAM_MEDIA}
)


class IdentityType(str, Enum):
    """Types of contact identifiers."""
    PHONE = "phone"
    EMAIL = "email"
    USERNAME = "username"


class MessageType(str, Enum):
    """Classification of message content."""
    TEXT = "text"
    MEDIA = "media"
    REACTION = "reaction"
    SYSTEM = "system"
    SHARE = "share"
    STICKER = "sticker"
    AUDIO = "audio"
    UNAVAILABLE_CONTENT = "unavailable_content"  # Deleted/expired shared content
    UNKNOWN = "unknown"


class SystemAction(str, Enum):
    """Types of system messages."""
    PARTICIPANT_ADDED = "participant_added"
    PARTICIPANT_REMOVED = "participant_removed"
    PARTICIPANT_LEFT = "participant_left"
    NAME_CHANGED = "name_changed"
    PHOTO_CHANGED = "photo_changed"
    MESSAGE_DELETED = "message_deleted"
    MESSAGE_UNSENT = "message_unsent"
    OTHER = "other"


class ImportStatus(str, Enum):
    """Import job status."""
    PENDING = "pending"
    RUNNING = "running"
    INDEXING = "indexing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

