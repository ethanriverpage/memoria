"""Reads the JSON files of DiscordChatExporter, which have both sides of a chat."""

import logging
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Union
from urllib.parse import urlparse

from common.preprocess.discord_chat_exporter import (
    DIRECT,
    DIRECT_GROUP,
    ChatExports,
    attachment_name,
    dicts,
    message_parts,
)
from viewer.db.enums import MessageType, Platform, SystemAction
from .base import parse_utc
from .types import (
    AttachmentRef,
    MeIdentity,
    MISSING_TIMESTAMP,
    NormalizedConversation,
    NormalizedMessage,
)

logger = logging.getLogger(__name__)

# What DiscordChatExporter describes in its own words. It only has numbers for some
_SYSTEM_TYPES = {
    "RecipientAdd",
    "RecipientRemove",
    "Call",
    "ChannelNameChange",
    "ChannelIconChange",
    "ChannelPinnedMessage",
    "GuildMemberJoin",
    "ThreadCreated",
    "PollResult",
    *(str(number) for number in range(8, 18)),
}

Record = Union[NormalizedConversation, NormalizedMessage]


class DiscordChatExporterReader:
    """
    Reads a folder with JSON files of DiscordChatExporter.
    
    Structure:
    discord-username-YYYYMMDD/
    ├── Direct Messages - Blake [123].json
    ├── Direct Messages - Blake [123].json_Files/   # Only with "Download assets"
    └── Club - general [456] [part 2].json
    
    The files don't say whose account they are from, so the name of the folder must.
    Without "Download assets", attachments are links. These expire, and this never
    opens them: such attachments are listed as missing.
    """
    
    def __init__(
        self,
        folder: Path,
        me: Optional[MeIdentity],
        normalize: Callable[[str], str],
    ):
        self.folder = folder
        self.me = me
        self._exports = ChatExports(folder, me.identifier if me else None, normalize)
    
    def extract(self) -> Iterator[Record]:
        """
        Extract the conversations and messages.
        
        Raises:
            ValueError: If a file is incomplete, or if it isn't clear who the owner is.
                Messages are not imported twice, so this can't be corrected later
        """
        for data in self._exports.read():
            yield from self._read_chat(data)
    
    def _read_chat(self, data: dict) -> Iterator[Record]:
        channel = data["channel"]
        channel_id = str(channel["id"])
        is_first = True
        for item in dicts(data.get("messages")):
            try:
                records = self._parse_message(item, channel_id)
            except Exception as e:
                logger.warning(f"Failed to parse a Discord message: {type(e).__name__}")
                continue
            if records and is_first:
                yield self._build_conversation(channel_id, channel, data.get("guild"))
                is_first = False
            yield from records
    
    def _build_conversation(
        self, channel_id: str, channel: dict, guild: Any
    ) -> NormalizedConversation:
        name = channel.get("name")
        if channel.get("type") == DIRECT:
            # Without a message of theirs, there is a name but no username
            identifier, display_name = f"unknown-{channel_id}", name or "Unknown user"
            partner = self._exports.partners.get(channel_id)
            if partner:
                identifier = self._exports.identify(partner)
                display_name = _display_name(partner)
            return NormalizedConversation(
                platform=Platform.DISCORD,
                platform_id=channel_id,
                participant_identifiers=[identifier],
                participant_display_names={identifier: display_name},
            )
        if channel.get("type") == DIRECT_GROUP:
            name = name or "Group chat"
        elif name and isinstance(guild, dict) and guild.get("name"):
            name = f"{name} in {guild['name']}"
        return NormalizedConversation(
            platform=Platform.DISCORD,
            platform_id=channel_id,
            name=name or "Unknown channel",
            is_group=True,
            # The others are found from their messages
            participant_identifiers=[self.me.identifier],
        )
    
    def _parse_message(self, item: dict, channel_id: str) -> list[NormalizedMessage]:
        """Parse a message and the reactions to it. Returns nothing if it is empty."""
        message_id = str(item["id"])
        author = item["author"]
        parts = message_parts(item)
        
        texts = [part.get("content") for part in parts]
        attachments = [
            self._parse_attachment(attachment)
            for part in parts
            for attachment in dicts(part.get("attachments"))
        ]
        has_files = bool(attachments)
        for sticker in (s for part in parts for s in dicts(part.get("stickers"))):
            if sticker.get("format") == "Lottie":  # An animation that nothing here can show
                texts.append(f"Sticker: {sticker.get('name')}")
            else:
                url = str(sticker.get("sourceUrl") or "")
                name = f"{sticker.get('name')}{Path(urlparse(url).path).suffix}"
                attachments.append(
                    self._parse_attachment({**sticker, "url": url, "fileName": name})
                )
        text = "\n".join(t for t in texts if t and t.strip())
        if not text and not attachments:
            # Such as what a bot wrote
            text = "\n".join(
                str(embed[key])
                for part in parts
                for embed in dicts(part.get("embeds"))
                for key in ("title", "description", "url")
                if embed.get(key)
            )
        if not text and not attachments:
            return []
        
        is_system = str(item.get("type")) in _SYSTEM_TYPES
        if is_system:
            message_type = MessageType.SYSTEM
            # Such as "Started a call that lasted 5 minutes."
            text = f"{_display_name(author)} {text[:1].lower()}{text[1:]}"
        elif has_files:
            message_type = MessageType.MEDIA
        elif attachments:
            message_type = MessageType.STICKER
        else:
            message_type = MessageType.TEXT
        message = self._build_message(
            message_id,
            channel_id,
            author,
            timestamp=parse_utc(item.get("timestamp")) or MISSING_TIMESTAMP,
            message_type=message_type,
            text=text or None,
            attachments=attachments,
            system_action=SystemAction.OTHER if is_system else None,
        )
        return [message, *self._parse_reactions(item, message)]
    
    def _parse_reactions(
        self, item: dict, message: NormalizedMessage
    ) -> Iterator[NormalizedMessage]:
        """Parse the reactions to a message. Their time isn't known, so it has the same."""
        for reaction in dicts(item.get("reactions")):
            emoji = reaction.get("emoji") or {}
            name = emoji.get("name")
            if not name:
                continue
            if emoji.get("id"):  # A custom one of a server, which is a picture
                name = f":{name}:"
            for user in dicts(reaction.get("users")):
                if not user.get("name"):
                    continue
                yield self._build_message(
                    f"{message.platform_id}:{user.get('id')}:{emoji.get('id') or name}",
                    message.conversation_id,
                    user,
                    timestamp=message.timestamp,
                    message_type=MessageType.REACTION,
                    reaction_type=f"emoji:{name}",
                    reaction_target_id=message.platform_id,
                )
    
    def _build_message(
        self, platform_id: str, channel_id: str, user: dict, **fields: Any
    ) -> NormalizedMessage:
        identifier = self._exports.identify(user)
        return NormalizedMessage(
            platform=Platform.DISCORD,
            platform_id=platform_id,
            conversation_id=channel_id,
            sender_identifier=identifier,
            is_from_me=identifier == self.me.identifier,
            raw_metadata={"sender_display_name": _display_name(user)},
            **fields,
        )
    
    def _parse_attachment(self, attachment: dict) -> AttachmentRef:
        """Find the file of an attachment, or describe where it would be."""
        name = attachment_name(attachment)
        path = self._exports.find_attachment(attachment)
        if path is None:
            attachment_id = str(attachment.get("id"))
            if not attachment_id.isdigit():
                attachment_id = "unknown"
            path = self.folder / "attachments" / attachment_id / name
        return AttachmentRef(source_path=path, original_filename=name)


def _display_name(user: dict) -> str:
    return str(user.get("nickname") or user["name"])
