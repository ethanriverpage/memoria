"""Platform processors package."""

from .base import Processor, BaseProcessor
from .types import (
    AttachmentRef,
    NormalizedConversation,
    NormalizedMessage,
    NormalizedMediaItem,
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
from .discord import DiscordProcessor
from .google_voice import GoogleVoiceProcessor
from .google_photos import GooglePhotosProcessor
from .snapchat_memories import SnapchatMemoriesProcessor
from .instagram_media import InstagramMediaProcessor

# Import Platform enum for registration
from viewer.db.enums import Platform


def _register_processors() -> None:
    """Register all platform processors with the global registry."""
    registry = get_registry()
    registry.register(Platform.IMESSAGE, IMessageProcessor())
    registry.register(Platform.GOOGLE_CHAT, GoogleChatProcessor())
    registry.register(Platform.SNAPCHAT, SnapchatProcessor())
    registry.register(Platform.INSTAGRAM, InstagramProcessor())
    registry.register(Platform.DISCORD, DiscordProcessor())
    registry.register(Platform.GOOGLE_VOICE, GoogleVoiceProcessor())
    registry.register(Platform.GOOGLE_PHOTOS, GooglePhotosProcessor())
    registry.register(Platform.SNAPCHAT_MEMORIES, SnapchatMemoriesProcessor())
    registry.register(Platform.INSTAGRAM_MEDIA, InstagramMediaProcessor())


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
    "NormalizedMediaItem",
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
    "DiscordProcessor",
    "GoogleVoiceProcessor",
    "GooglePhotosProcessor",
    "SnapchatMemoriesProcessor",
    "InstagramMediaProcessor",
]
