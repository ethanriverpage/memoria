"""Discord processor for data packages and files of DiscordChatExporter."""

import json
import logging
import re
from pathlib import Path
from typing import Any, Iterator, Optional, Union
from urllib.parse import unquote, urlparse

from common.detection import detect_from_dirname
from common.preprocess.discord_chat_exporter import count_messages, find_files
from viewer.db.enums import MessageType, Platform
from .base import BaseProcessor, parse_utc
from .discord_chat_exporter import DiscordChatExporterReader
from .types import (
    AttachmentRef,
    MeIdentity,
    MISSING_TIMESTAMP,
    NormalizedConversation,
    NormalizedMessage,
)

logger = logging.getLogger(__name__)

# How index.json names a direct conversation, such as "Direct Message with name#0"
_DIRECT_MESSAGE = re.compile(r"Direct Message with (?P<name>.+)")
_UNKNOWN = "Unknown Participant"


class DiscordProcessor(BaseProcessor):
    """
    Processor for Discord data packages.
    
    Structure:
    discord-username-YYYYMMDD/
    ├── Account/
    │   └── user.json
    └── Messages/
        ├── index.json             # Channel ID -> readable name
        └── c{channel ID}/
            ├── channel.json
            └── messages.json      # Only what the owner sent
    
    The package has links to attachments instead of the files. They expire, and this
    never opens them: attachments are listed as missing.
    
    Instead of that, or as well, the folder can have JSON files of DiscordChatExporter.
    """
    
    @property
    def platform_name(self) -> str:
        return "Discord"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect a Discord package, or files of DiscordChatExporter."""
        messages_dir = path / "Messages"
        if (messages_dir / "index.json").is_file() and self._channels(path):
            return True, 1.0
        if find_files(path):
            return True, 1.0
        return False, 0.0
    
    def estimate_count(self, path: Path) -> int:
        """Count the messages."""
        return count_messages(path) + sum(
            len(self._load_messages(folder)) for folder in self._channels(path)
        )
    
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Get the owner from user.json, or from the name of the folder."""
        user = self._load(path / "Account" / "user.json", dict)
        username = user.get("username") or detect_from_dirname(path, "discord")
        if not username:
            return None
        return MeIdentity(
            platform=Platform.DISCORD,
            identifier=self._normalize_username(str(username)),
            display_name=user.get("global_name"),
        )
    
    def extract(
        self, path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract from a Discord package, or from files of DiscordChatExporter."""
        me = self.get_me_identity(path)
        # First, as the messages that are in both are more complete there
        if find_files(path):
            yield from DiscordChatExporterReader(
                path, me, self._normalize_username
            ).extract()
        
        owner_id = str(self._load(path / "Account" / "user.json", dict).get("id") or "")
        names = self._load(path / "Messages" / "index.json", dict)
        
        for folder in self._channels(path):
            messages = []
            for item in self._load_messages(folder):
                try:
                    message = self._parse_message(item, folder, me)
                except Exception as e:
                    logger.warning(f"Failed to parse a Discord message: {e}")
                    continue
                if message:
                    messages.append(message)
            if messages:
                yield self._build_conversation(folder, names, me, owner_id)
                yield from messages
    
    def _channels(self, path: Path) -> list[Path]:
        """List the folders of the channels."""
        try:
            return sorted(
                p for p in (path / "Messages").iterdir()
                if re.fullmatch(r"c?\d+", p.name) and p.is_dir()
            )
        except OSError:
            return []
    
    @staticmethod
    def _load(path: Path, kind: type) -> Any:
        """Read a JSON file. Returns an empty value if it isn't there or not usable."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return kind()
        except (OSError, ValueError) as e:
            logger.warning(f"Failed to read {path.name}: {e}")
            return kind()
        return data if isinstance(data, kind) else kind()
    
    def _load_messages(self, folder: Path) -> list[dict]:
        messages = self._load(folder / "messages.json", list)
        return [message for message in messages if isinstance(message, dict)]
    
    def _build_conversation(
        self, folder: Path, names: dict, me: Optional[MeIdentity], owner_id: str
    ) -> NormalizedConversation:
        """Describe a channel, as far as the package does."""
        channel = self._load(folder / "channel.json", dict)
        channel_id = folder.name.lstrip("c")
        listed = str(names.get(channel_id) or "")
        if listed == "None":  # What Discord writes for a group without a name
            listed = ""
        direct = _DIRECT_MESSAGE.fullmatch(listed)
        
        # Older packages have numbers as types
        if direct or channel.get("type") in ("DM", 1):
            username = direct["name"].removesuffix("#0") if direct else ""
            display_name = None
            if not username or username == _UNKNOWN:
                # Only the ID tells apart people whose account is gone
                recipients = [str(r) for r in channel.get("recipients") or []]
                others = [r for r in recipients if r != owner_id]
                username = f"unknown-{others[0] if others else channel_id}"
                display_name = "Unknown user"
            return NormalizedConversation(
                platform=Platform.DISCORD,
                platform_id=channel_id,
                participant_identifiers=[username],
                participant_display_names={username: display_name or username},
            )
        
        name = channel.get("name")
        guild = channel.get("guild")
        if name and isinstance(guild, dict) and guild.get("name"):
            name = f"{name} in {guild['name']}"
        is_group_chat = channel.get("type") in ("GROUP_DM", 3)
        return NormalizedConversation(
            platform=Platform.DISCORD,
            platform_id=channel_id,
            name=name or listed or ("Group chat" if is_group_chat else "Unknown channel"),
            is_group=True,
            participant_identifiers=[me.identifier] if me else [],
        )
    
    def _parse_message(
        self, item: dict, folder: Path, me: Optional[MeIdentity]
    ) -> Optional[NormalizedMessage]:
        """Parse a message. Returns None if there is nothing in it."""
        text = item.get("Contents") or ""
        attachments = [
            self._parse_attachment(url, folder)
            for url in (item.get("Attachments") or "").split()
        ]
        # Joining a server, or something that only had an embed
        if not text.strip() and not attachments:
            return None
        return NormalizedMessage(
            platform=Platform.DISCORD,
            platform_id=str(item["ID"]),
            conversation_id=folder.name.lstrip("c"),
            sender_identifier=me.identifier if me else None,
            timestamp=parse_utc(item.get("Timestamp")) or MISSING_TIMESTAMP,
            message_type=MessageType.MEDIA if attachments else MessageType.TEXT,
            text=text or None,
            is_from_me=True,
            attachments=attachments,
        )
    
    @staticmethod
    def _parse_attachment(url: str, folder: Path) -> AttachmentRef:
        """Describe the file that a link leads to, which isn't in the package."""
        parts = [unquote(part) for part in urlparse(url).path.split("/") if part]
        # Never a path, as the name comes from somebody else
        name = Path(parts[-1].replace("\\", "/")).name if parts else ""
        attachment_id = parts[-2] if len(parts) > 1 and parts[-2].isdigit() else "unknown"
        return AttachmentRef(
            source_path=folder / "attachments" / attachment_id / (name or "file"),
            original_filename=name or "file",
        )
