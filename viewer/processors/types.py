"""Normalized data structures emitted by platform processors."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from viewer.db.enums import Platform, MessageType, SystemAction


# Stands in for a date the export does not give. A fixed value keeps message IDs
# built from it stable between imports, and sorts first rather than as newest.
MISSING_TIMESTAMP = datetime(1970, 1, 1, tzinfo=timezone.utc)

# Messages told apart by their files when they have no text
FILE_MESSAGE_TYPES = (MessageType.MEDIA, MessageType.STICKER, MessageType.AUDIO)

# Older versions left out the "v2", and had the sender's name in the ID
INSTAGRAM_ID_PREFIX = "instagram:v2:"


@dataclass
class AttachmentRef:
    """Reference to a media file in the export."""

    source_path: Path  # Where file currently lives in export
    original_filename: str
    mime_type: Optional[str] = None

    def exists(self) -> bool:
        """Check if the source file exists."""
        return self.source_path.exists()


@dataclass
class NormalizedConversation:
    """
    A conversation as extracted from a platform export.

    Processors yield these before their messages to establish conversation context.
    """

    platform: Platform
    platform_id: str  # Platform's native conversation identifier

    name: Optional[str] = None  # Group chat name (None for DMs)
    is_group: bool = False
    photo_data: Optional[bytes] = None  # Group chat photo binary data (JPEG)

    participant_identifiers: list[str] = field(default_factory=list)
    """Raw identifiers (phone, email, username) - not resolved to contacts yet."""

    participant_display_names: dict[str, str] = field(default_factory=dict)
    """Optional display names for participants (identifier -> display_name)."""


@dataclass
class NormalizedMessage:
    """
    A message as extracted from a platform export.

    This is the common format that all processors emit.
    Identity resolution and persistence happen downstream.
    """

    platform: Platform
    conversation_id: (
        str  # Platform's conversation identifier (links to NormalizedConversation)
    )
    sender_identifier: Optional[str]  # Raw: phone, email, username (None for some system messages)
    timestamp: datetime  # UTC normalized
    message_type: MessageType

    # Content
    text: Optional[str] = None

    # Platform-specific ID (if available)
    platform_id: Optional[str] = None

    # Direction
    is_from_me: bool = False

    # Attachments
    attachments: list[AttachmentRef] = field(default_factory=list)

    # Reaction-specific
    reaction_type: Optional[str] = None  # e.g., 'heart', 'laugh', 'emoji:thumbsup'
    reaction_target_id: Optional[str] = None  # Platform ID of target message

    # System message specific
    system_action: Optional[SystemAction] = None

    # Preserve platform-specific data
    raw_metadata: dict = field(default_factory=dict)

    def generate_canonical_id(self) -> str:
        """
        Generate the canonical message ID for deduplication.

        Format depends on platform:
        - iMessage: imessage:{guid} or imessage:{guid}:v{n} for edits
        - Google Chat: google_chat:{message_id}
        - Snapchat: snapchat:{conv_id}:{timestamp_micros}:{sender}:{content_hash}
        - Instagram: instagram:v2:{conv_id}:{timestamp}:{content_hash}
        - Discord: discord:{message_id}
        - Google Voice: google_voice:{ID that its processor builds from the content}

        Instagram's exports have no message IDs, and the names in them change.
        So this ID leaves out the sender, and only tells messages apart that were
        read together. viewer/pipeline/instagram_matching.py finds the same
        message in two exports.

        For media messages without text, uses attachment filenames in the content
        hash to avoid collisions when multiple photos/videos are sent in quick
        succession (common behavior that would otherwise cause data loss).
        """
        import hashlib

        if self.platform == Platform.IMESSAGE:
            base_id = f"imessage:{self.platform_id}"
            # Handle edits via raw_metadata
            if self.raw_metadata.get("edit_version"):
                return f"{base_id}:v{self.raw_metadata['edit_version']}"
            return base_id

        elif self.platform in (
            Platform.GOOGLE_CHAT,
            Platform.DISCORD,
            Platform.GOOGLE_VOICE,
        ):
            return f"{self.platform.value}:{self.platform_id}"

        elif self.platform == Platform.SNAPCHAT:
            # Snapchat needs content hash for ID
            # For media messages without text, include attachment filenames
            # to avoid collisions when multiple photos are sent rapidly
            is_media_without_text = (
                self.message_type in FILE_MESSAGE_TYPES
                and not self.text
            )
            if is_media_without_text and self.attachments:
                attachment_names = sorted(
                    a.original_filename or "" for a in self.attachments
                )
                content = ":".join(attachment_names)
            else:
                content = self.text or ""
            content_hash = hashlib.sha256(content.encode()).hexdigest()[:12]
            timestamp_micros = self.raw_metadata.get("timestamp_micros") or int(
                self.timestamp.timestamp() * 1_000_000
            )
            sender = self.sender_identifier or "system"
            return f"snapchat:{self.conversation_id}:{timestamp_micros}:{sender}:{content_hash}"

        elif self.platform == Platform.INSTAGRAM:
            # Instagram needs content hash due to timestamp precision limitations
            # For reactions: include reaction_type and parent timestamp to avoid
            # deduplicating multiple reactions from same person in same minute
            if self.message_type == MessageType.REACTION:
                # Include reaction emoji and parent message timestamp in hash
                parent_ts = self.raw_metadata.get("parent_timestamp", "")
                content = f"{self.reaction_type or ''}:{parent_ts}"
                ts_str = self.timestamp.strftime("%Y%m%d%H%M")
            else:
                # For media messages without text, use finer timestamp precision
                # and attachment filenames to avoid collisions when multiple
                # photos/videos are sent in the same minute
                is_media_without_text = (
                    self.message_type in FILE_MESSAGE_TYPES
                    and not self.text
                )
                if is_media_without_text:
                    # Use second-level precision for media (Instagram doesn't have microseconds)
                    ts_str = self.timestamp.strftime("%Y%m%d%H%M%S")
                    if self.attachments:
                        attachment_names = sorted(
                            a.original_filename or "" for a in self.attachments
                        )
                        content = ":".join(attachment_names)
                    else:
                        content = ""
                else:
                    # Text messages use minute precision
                    ts_str = self.timestamp.strftime("%Y%m%d%H%M")
                    content = self.text or ""
            content_hash = hashlib.sha256(content.encode()).hexdigest()[:12]
            base_id = (
                f"{INSTAGRAM_ID_PREFIX}{self.conversation_id}:{ts_str}:{content_hash}"
            )
            # Tells apart messages with the same content within the same minute
            occurrence = self.raw_metadata.get("occurrence", 1)
            return f"{base_id}:{occurrence}" if occurrence > 1 else base_id

        else:
            raise ValueError(f"Unknown platform: {self.platform}")


@dataclass
class NormalizedMediaItem:
    """A photo or video as extracted from an export, which doesn't belong to a message."""

    platform: Platform
    file: AttachmentRef
    timestamp: datetime  # UTC normalized
    caption: Optional[str] = None
    album: Optional[str] = None


@dataclass
class MeIdentity:
    """
    Information about the export owner's identity on a platform.

    Processors extract this from export metadata to identify "me" messages.
    """

    platform: Platform
    identifier: str  # Phone, email, or username
    display_name: Optional[str] = None

    # For platforms with multiple accounts in one export
    account_id: Optional[str] = None


@dataclass
class ExportInfo:
    """Information about a discovered export."""

    path: Path
    platform: Platform
    confidence: float  # Detection confidence 0.0-1.0
    estimated_messages: int = 0  # Or photos and videos, for a platform with only these
    me_identity: Optional[MeIdentity] = None


@dataclass
class ImportProgress:
    """Current import progress state."""

    phase: str  # 'scanning', 'importing', 'indexing', 'complete'
    current_export: Optional[str] = None
    current_platform: Optional[str] = None

    # Overall progress
    total_exports: int = 0
    completed_exports: int = 0

    # Message progress
    messages_processed: int = 0
    messages_total: int = 0

    # Stats
    messages_added: int = 0
    messages_skipped: int = 0
    messages_failed: int = 0
    contacts_created: int = 0

    # Index progress (for Phase 5)
    index_current: int = 0
    index_total: int = 0

    @property
    def percent(self) -> int:
        """Calculate progress percentage."""
        if self.phase == "indexing":
            if self.index_total == 0:
                return 0
            return min(100, int(100 * self.index_current / self.index_total))
        if self.messages_total == 0:
            return 0
        # The total is an estimate, so it can be exceeded
        return min(100, int(100 * self.messages_processed / self.messages_total))
