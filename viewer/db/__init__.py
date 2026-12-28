"""Database package for messages storage."""

from .connection import (
    init_database,
    create_connection,
    get_connection,
    get_transaction,
    get_db_path,
    set_import_connection,
    clear_import_connection,
    init_pool,
    close_pool,
    exclusive_database_access,
)
from .models import (
    Contact,
    ContactIdentity,
    ContactWithIdentities,
    Conversation,
    ConversationParticipant,
    ConversationWithDetails,
    Message,
    MessageWithSender,
    MessageSender,
    ReactorInfo,
    ReactionSummary,
    Attachment,
    AttachmentResponse,
    ImportLog,
    ImportProgress,
    ExportProgress,
    ImportStatusResponse,
    SuggestedMatch,
    SuggestedMatchResponse,
    MergeHistory,
    MergeHistoryResponse,
    Stats,
    PlatformStats,
    TimelineStats
)
from .enums import (
    Platform,
    IdentityType,
    MessageType,
    SystemAction,
    ImportStatus
)

__all__ = [
    # Connection
    "init_database",
    "create_connection",
    "get_connection",
    "get_transaction",
    "get_db_path",
    "set_import_connection",
    "clear_import_connection",
    "init_pool",
    "close_pool",
    "exclusive_database_access",
    # Models - Contacts
    "Contact",
    "ContactIdentity",
    "ContactWithIdentities",
    # Models - Conversations
    "Conversation",
    "ConversationParticipant",
    "ConversationWithDetails",
    # Models - Messages
    "Message",
    "MessageWithSender",
    "MessageSender",
    "ReactorInfo",
    "ReactionSummary",
    # Models - Attachments
    "Attachment",
    "AttachmentResponse",
    # Models - Import
    "ImportLog",
    "ImportProgress",
    "ExportProgress",
    "ImportStatusResponse",
    # Models - Matches
    "SuggestedMatch",
    "SuggestedMatchResponse",
    # Models - Merge History
    "MergeHistory",
    "MergeHistoryResponse",
    # Models - Stats
    "Stats",
    "PlatformStats",
    "TimelineStats",
    # Enums
    "Platform",
    "IdentityType",
    "MessageType",
    "SystemAction",
    "ImportStatus",
]

