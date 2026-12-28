"""Platform processors package."""

from .base import Processor, BaseProcessor
from .types import (
    AttachmentRef,
    NormalizedConversation,
    NormalizedMessage,
    MeIdentity,
    ExportInfo,
    ImportProgress,
)
from .registry import get_registry, register_processor, ProcessorRegistry

# Import platform processors
from .imessage import IMessageProcessor
from .google_chat import GoogleChatProcessor
from .snapchat import SnapchatProcessor
from .instagram import InstagramProcessor

# Import Platform enum for registration
from viewer.db.enums import Platform


def _register_processors() -> None:
    """Register all platform processors with the global registry."""
    registry = get_registry()
    registry.register(Platform.IMESSAGE, IMessageProcessor())
    registry.register(Platform.GOOGLE_CHAT, GoogleChatProcessor())
    registry.register(Platform.SNAPCHAT, SnapchatProcessor())
    registry.register(Platform.INSTAGRAM, InstagramProcessor())


# Auto-register processors on import
_register_processors()


__all__ = [
    # Protocol and base class
    "Processor",
    "BaseProcessor",
    # Types
    "AttachmentRef",
    "NormalizedConversation",
    "NormalizedMessage",
    "MeIdentity",
    "ExportInfo",
    "ImportProgress",
    # Registry
    "ProcessorRegistry",
    "get_registry",
    "register_processor",
    # Processors
    "IMessageProcessor",
    "GoogleChatProcessor",
    "SnapchatProcessor",
    "InstagramProcessor",
]
