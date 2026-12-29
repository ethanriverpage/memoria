"""Reads the JSON files of DiscordChatExporter, which have both sides of a chat."""

import json
import logging
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Iterator, Optional, Union
from urllib.parse import urlparse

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

# How every file starts. Reading that is enough to recognize one
_START = re.compile(r'\s*\{\s*"guild"\s*:\s*\{\s*"id"\s*:')
_START_LENGTH = 200
# How every complete file ends
_END = re.compile(rb'"messageCount"\s*:\s*(\d+)\s*\}\s*$')
_END_LENGTH = 200

_DIRECT = "DirectTextChat"
_DIRECT_GROUP = "DirectGroupTextChat"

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


def find_files(folder: Path) -> list[Path]:
    """List the files of DiscordChatExporter that are directly in a folder."""
    try:
        return sorted(
            path
            for path in folder.iterdir()
            if path.suffix.lower() == ".json"
            and not path.name.startswith(".")
            and _is_export(path)
        )
    except OSError:
        return []


def count_messages(folder: Path) -> int:
    """Count the messages, from what the files say about themselves."""
    return sum(_read_count(path) or 0 for path in find_files(folder))


def _is_export(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as file:
            return bool(_START.match(file.read(_START_LENGTH)))
    except OSError:
        return False


def _read_count(path: Path) -> Optional[int]:
    """Read the number of messages. Returns None if the end of the file is missing."""
    try:
        with path.open("rb") as file:
            size = file.seek(0, 2)
            file.seek(max(0, size - _END_LENGTH))
            found = _END.search(file.read())
    except OSError:
        return None
    return int(found[1]) if found else None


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
        self._normalize = normalize
        # Channel ID -> identifier and name of the other person in a direct chat
        self._partners: dict[str, tuple[str, str]] = {}
    
    def extract(self) -> Iterator[Record]:
        """
        Extract the conversations and messages.
        
        Raises:
            ValueError: If a file is incomplete, or if it isn't clear who the owner is.
                Messages are not imported twice, so this can't be corrected later
        """
        files = find_files(self.folder)
        broken = [path.name for path in files if _read_count(path) is None]
        if broken:
            raise ValueError(
                f"{len(broken)} files are incomplete, such as \"{broken[0]}\". "
                "Export these chats again, or remove the files."
            )
        if self.me is None:
            raise ValueError(
                "Rename the folder to discord-USERNAME-YYYYMMDD, with your Discord "
                "username, so that your own messages can be recognized."
            )
        self._find_partners(files)
        for path in files:
            yield from self._read_file(path)
    
    def _find_partners(self, files: list[Path]) -> None:
        """Find out who the direct chats are with, which can be in several files."""
        people: dict[str, dict[str, str]] = {}
        for path in files:
            if self._read_channel_type(path) != _DIRECT:
                continue
            data = self._load(path)
            found = people.setdefault(str(data["channel"]["id"]), {})
            for message in _dicts(data.get("messages")):
                author = message.get("author")
                if isinstance(author, dict) and author.get("name"):
                    found[self._identifier(author)] = _display_name(author)
        for channel_id, found in people.items():
            others = [p for p in found.items() if p[0] != self.me.identifier]
            if len(others) > 1:
                raise ValueError(
                    f"\"{self.me.identifier}\" is in the name of the folder, but isn't "
                    "one of the two people in a direct chat. Rename the folder to "
                    "discord-USERNAME-YYYYMMDD, with your Discord username."
                )
            if others:
                self._partners[channel_id] = others[0]
    
    @staticmethod
    def _read_channel_type(path: Path) -> Optional[str]:
        """Read the type of the channel, without the messages of a large server."""
        with path.open(encoding="utf-8-sig") as file:
            start = file.read(20_000)
        found = re.search(r'"channel"\s*:\s*\{\s*"id"\s*:\s*"\d+",\s*"type"\s*:\s*"(\w+)"', start)
        return found[1] if found else None
    
    @staticmethod
    def _load(path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            data["channel"]["id"]
        except (ValueError, KeyError, TypeError):
            raise ValueError(
                f"\"{path.name}\" is damaged. Export this chat again, or remove the file."
            ) from None
        return data
    
    def _read_file(self, path: Path) -> Iterator[Record]:
        data = self._load(path)
        channel = data["channel"]
        channel_id = str(channel["id"])
        is_first = True
        for item in _dicts(data.get("messages")):
            try:
                records = self._parse_message(item, channel_id, path.parent)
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
        if channel.get("type") == _DIRECT:
            # Without a message of theirs, there is a name but no username
            identifier, display_name = self._partners.get(
                channel_id, (f"unknown-{channel_id}", name or "Unknown user")
            )
            return NormalizedConversation(
                platform=Platform.DISCORD,
                platform_id=channel_id,
                participant_identifiers=[identifier],
                participant_display_names={identifier: display_name},
            )
        if channel.get("type") == _DIRECT_GROUP:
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
    
    def _parse_message(
        self, item: dict, channel_id: str, folder: Path
    ) -> list[NormalizedMessage]:
        """Parse a message and the reactions to it. Returns nothing if it is empty."""
        message_id = str(item["id"])
        author = item["author"]
        forwarded = item.get("forwardedMessage")
        parts = [item] + ([forwarded] if isinstance(forwarded, dict) else [])
        
        texts = [part.get("content") for part in parts]
        attachments = [
            self._parse_attachment(attachment, folder)
            for part in parts
            for attachment in _dicts(part.get("attachments"))
        ]
        has_files = bool(attachments)
        for sticker in (s for part in parts for s in _dicts(part.get("stickers"))):
            if sticker.get("format") == "Lottie":  # An animation that nothing here can show
                texts.append(f"Sticker: {sticker.get('name')}")
            else:
                url = str(sticker.get("sourceUrl") or "")
                name = f"{sticker.get('name')}{Path(urlparse(url).path).suffix}"
                attachments.append(
                    self._parse_attachment({**sticker, "url": url, "fileName": name}, folder)
                )
        text = "\n".join(t for t in texts if t and t.strip())
        if not text and not attachments:
            # Such as what a bot wrote
            text = "\n".join(
                str(embed[key])
                for part in parts
                for embed in _dicts(part.get("embeds"))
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
        for reaction in _dicts(item.get("reactions")):
            emoji = reaction.get("emoji") or {}
            name = emoji.get("name")
            if not name:
                continue
            if emoji.get("id"):  # A custom one of a server, which is a picture
                name = f":{name}:"
            for user in _dicts(reaction.get("users")):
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
        identifier = self._identifier(user)
        return NormalizedMessage(
            platform=Platform.DISCORD,
            platform_id=platform_id,
            conversation_id=channel_id,
            sender_identifier=identifier,
            is_from_me=identifier == self.me.identifier,
            raw_metadata={"sender_display_name": _display_name(user)},
            **fields,
        )
    
    def _identifier(self, user: dict) -> str:
        """Return the username, in the way that data packages from Discord have it."""
        name = self._normalize(str(user["name"]))
        discriminator = str(user.get("discriminator") or "0000")
        if user.get("isBot"):
            # A webhook can have the name of anybody
            if discriminator == "0000":
                return f"bot-{user.get('id')}"
        elif name == self.me.identifier:
            return name
        return name if discriminator in ("0000", "0") else f"{name}#{discriminator}"
    
    @staticmethod
    def _parse_attachment(attachment: dict, folder: Path) -> AttachmentRef:
        """Find the file of an attachment, or describe where it would be."""
        url = str(attachment.get("url") or "")
        # Never a path, as the name comes from somebody else
        name = PureWindowsPath(str(attachment.get("fileName") or "")).name or "file"
        if urlparse(url).scheme not in ("http", "https"):
            # Relative to the JSON file, also if that was written on Windows
            path = folder / url.replace("\\", "/")
            if url and path.resolve().is_relative_to(folder.resolve()) and path.is_file():
                return AttachmentRef(source_path=path, original_filename=name)
        attachment_id = str(attachment.get("id"))
        if not attachment_id.isdigit():
            attachment_id = "unknown"
        return AttachmentRef(
            source_path=folder / "attachments" / attachment_id / name,
            original_filename=name,
        )


def _dicts(items: Any) -> list[dict]:
    """Return the usable items of a list, which may not be there."""
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def _display_name(user: dict) -> str:
    return str(user.get("nickname") or user["name"])
