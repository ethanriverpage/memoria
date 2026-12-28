"""Pydantic models for database entities."""

from datetime import datetime, timezone
from typing import Optional
from pydantic import BaseModel, Field
from uuid import uuid4

from .enums import Platform, IdentityType, MessageType, SystemAction, ImportStatus


def utcnow() -> datetime:
    """Return current UTC time as timezone-aware datetime."""
    return datetime.now(timezone.utc)


def generate_uuid() -> str:
    """Generate a new UUID string."""
    return str(uuid4())


# CONTACTS


class Contact(BaseModel):
    """Person with multiple identities across platforms."""

    id: str = Field(default_factory=generate_uuid)
    display_name: Optional[str] = None
    is_me: bool = False
    has_photo: bool = False  # True if photo_data BLOB exists in DB

    message_count: int = 0
    first_message_at: Optional[datetime] = None
    last_message_at: Optional[datetime] = None

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ContactIdentity(BaseModel):
    """Identity (phone, email, username) on a platform."""

    id: str = Field(default_factory=generate_uuid)
    contact_id: str

    platform: Platform
    identity_type: IdentityType
    identity_value: str  # Normalized
    display_name: Optional[str] = None

    is_primary: bool = False
    in_weaver: bool = False

    created_at: datetime = Field(default_factory=utcnow)


class ContactWithIdentities(Contact):
    """Contact with all associated identities."""

    identities: list[ContactIdentity] = []


# CONVERSATIONS


class Conversation(BaseModel):
    """Conversation thread on a platform."""

    id: str = Field(default_factory=generate_uuid)
    platform: Platform
    platform_id: Optional[str] = None

    name: Optional[str] = None
    is_group: bool = False
    contact_id: Optional[str] = None  # For 1:1 conversations

    message_count: int = 0
    first_message_at: Optional[datetime] = None
    last_message_at: Optional[datetime] = None
    last_message_preview: Optional[str] = None
    last_message_is_from_me: Optional[bool] = None

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ConversationParticipant(BaseModel):
    """Participant in a group conversation."""

    id: str = Field(default_factory=generate_uuid)
    conversation_id: str
    identity_id: str

    joined_at: Optional[datetime] = None
    left_at: Optional[datetime] = None


class ConversationWithDetails(Conversation):
    """Conversation with related data for API responses."""

    contact_name: Optional[str] = None
    contact_photo_url: Optional[str] = None
    identity_value: Optional[str] = None  # e.g., @username
    participants: list[str] = []  # Display names for group chats


# MESSAGES


class Message(BaseModel):
    """Message in a conversation."""

    id: str  # Canonical ID - not auto-generated, must be provided
    platform: Platform
    platform_id: Optional[str] = None

    conversation_id: str
    sender_identity_id: Optional[str] = None
    source_identity_id: Optional[str] = None  # Which "me" identity sent it

    timestamp: datetime

    message_type: MessageType
    text: Optional[str] = None

    is_from_me: bool = False

    # Reaction fields
    reaction_type: Optional[str] = None
    reaction_target_id: Optional[str] = None

    # System message fields
    system_action: Optional[SystemAction] = None

    # Deduplication
    dedup_key: Optional[str] = None

    raw_metadata: Optional[dict] = None

    deleted_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow)


class MessageSender(BaseModel):
    """Sender information for message display."""

    identity_id: str
    contact_id: str
    display_name: str
    is_me: bool


class ReactorInfo(BaseModel):
    """Who reacted to a message."""

    contact_id: str
    name: str


class ReactionSummary(BaseModel):
    """Aggregated reactions on a message."""

    emoji: str
    count: int
    reactors: list[ReactorInfo]


class MessageWithSender(Message):
    """Message with sender information for API responses."""

    sender: Optional[MessageSender] = None
    attachments: list["Attachment"] = []
    reactions: list[ReactionSummary] = []


# ATTACHMENTS


class Attachment(BaseModel):
    """Media attachment on a message."""

    id: str = Field(default_factory=generate_uuid)
    message_id: str

    source_path: Optional[str] = None  # Absolute path to file in export directory
    original_filename: Optional[str] = None
    mime_type: Optional[str] = None
    size_bytes: Optional[int] = None

    width: Optional[int] = None
    height: Optional[int] = None
    duration_ms: Optional[int] = None

    has_thumbnail: bool = False  # True if thumbnail_data BLOB exists in DB

    is_missing: bool = False
    checksum: Optional[str] = None

    created_at: datetime = Field(default_factory=utcnow)


class AttachmentResponse(BaseModel):
    """Attachment for API responses."""

    id: str
    type: str  # 'image', 'video', 'audio', 'file'
    url: str
    thumbnail_url: Optional[str] = None
    filename: Optional[str] = None
    mime_type: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    size_bytes: Optional[int] = None


# IMPORT


class ImportLog(BaseModel):
    """Import operation record."""

    id: str = Field(default_factory=generate_uuid)
    started_at: datetime = Field(default_factory=utcnow)
    completed_at: Optional[datetime] = None

    status: ImportStatus = ImportStatus.PENDING

    export_paths: list[str] = []

    messages_added: int = 0
    messages_skipped: int = 0
    messages_failed: int = 0
    contacts_created: int = 0
    contacts_merged: int = 0

    error_message: Optional[str] = None
    error_details: Optional[dict] = None


class ImportProgress(BaseModel):
    """Progress within an import phase."""

    current: int
    total: int
    percent: int


class ExportProgress(BaseModel):
    """Progress of a single export."""

    platform: str
    path: str
    status: str
    messages: int = 0


class ImportStatusResponse(BaseModel):
    """Current import status for API response."""

    import_id: Optional[str] = None
    status: str
    phase: Optional[str] = None
    progress: Optional[ImportProgress] = None
    exports_processing: list[ExportProgress] = []
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None


# SUGGESTED MATCHES


class SuggestedMatch(BaseModel):
    """Suggested contact merge."""

    id: str = Field(default_factory=generate_uuid)
    contact_a_id: str
    contact_b_id: str

    confidence: float
    reason: Optional[str] = None

    status: str = "pending"

    created_at: datetime = Field(default_factory=utcnow)
    resolved_at: Optional[datetime] = None


class SuggestedMatchResponse(BaseModel):
    """Suggested match for API response."""

    id: str
    contact_a: ContactWithIdentities
    contact_b: ContactWithIdentities
    confidence: float
    reason: Optional[str] = None


# MERGE HISTORY


class MergeHistory(BaseModel):
    """Record of a contact merge operation."""

    id: str = Field(default_factory=generate_uuid)
    source_contact_id: str
    target_contact_id: str
    merged_at: datetime = Field(default_factory=utcnow)

    merge_type: str  # 'auto:phone', 'auto:email', 'auto:name', 'manual', 'suggestion'
    reason: Optional[str] = None

    source_snapshot: Optional[dict] = None  # JSON of source contact before merge
    triggered_by: str = "user"  # 'import' or 'user'


class MergeHistoryResponse(BaseModel):
    """Merge history entry for API response."""

    id: str
    source_contact_name: Optional[str] = None
    target_contact_name: Optional[str] = None
    target_contact_id: str
    merged_at: datetime
    merge_type: str
    reason: Optional[str] = None
    triggered_by: str
    source_snapshot: Optional[dict] = None


# STATS


class PlatformStats(BaseModel):
    """Stats for a single platform."""

    messages: int
    contacts: int
    conversations: int


class TimelineStats(BaseModel):
    """Timeline statistics."""

    first_message: Optional[datetime] = None
    last_message: Optional[datetime] = None
    by_year: dict[str, int] = {}


class Stats(BaseModel):
    """Database statistics."""

    total_messages: int
    total_contacts: int
    total_conversations: int
    by_platform: dict[str, PlatformStats]
    timeline: TimelineStats


# Rebuild forward references for models with forward refs
MessageWithSender.model_rebuild()
