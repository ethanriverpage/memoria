"""Reads the JSON files of DiscordChatExporter, which have both sides of a chat."""

import json
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlparse

# How every file starts. Reading that is enough to recognize one
_START = re.compile(r'\s*\{\s*"guild"\s*:\s*\{\s*"id"\s*:')
_START_LENGTH = 200
# How every complete file ends
_END = re.compile(rb'"messageCount"\s*:\s*(\d+)\s*\}\s*$')
_END_LENGTH = 200
_CHANNEL_TYPE = re.compile(
    r'"channel"\s*:\s*\{\s*"id"\s*:\s*"\d+",\s*"type"\s*:\s*"(\w+)"'
)

# Types of channels
DIRECT = "DirectTextChat"
DIRECT_GROUP = "DirectGroupTextChat"

# Kinds of pictures that are saved next to the attachments
EMOJI = "emoji"  # And stickers
PREVIEW = "preview"  # Of a link in a message
PROFILE = "profile"  # Of a person or server
_KINDS = {
    "embeds": PREVIEW,
    "emoji": EMOJI,
    "inlineEmojis": EMOJI,
    "stickers": EMOJI,
}


def find_files(folder: Path) -> List[Path]:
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


def normalize_username(name: str) -> str:
    """Return a username in the form that is used to compare it."""
    return name.strip().lower().lstrip("@")


class ChatExports:
    """The files of DiscordChatExporter in a folder.

    Attributes:
        partners: The other person of each direct chat, by the ID of the channel. Known
            once read() returned the first file. Those who never wrote are missing.
    """

    def __init__(
        self,
        folder: Path,
        owner: Optional[str],
        normalize: Callable[[str], str] = normalize_username,
    ):
        """Prepare to read a folder.

        Args:
            folder: The export.
            owner: Normalized username of the person whose export this is. The files
                don't say it.
            normalize: How to normalize the other usernames.
        """
        self.folder = folder
        self.owner = owner
        self.partners: Dict[str, dict] = {}
        self._normalize = normalize

    def read(self) -> Iterator[dict]:
        """Return the content of each file, which has a channel with an ID.

        Raises:
            ValueError: If a file is incomplete, or if it isn't clear who the owner is.
                The message is meant for the user.
        """
        files = find_files(self.folder)
        broken = [path.name for path in files if _read_count(path) is None]
        if broken:
            raise ValueError(
                f'{len(broken)} files are incomplete, such as "{broken[0]}". '
                "Export these chats again, or remove the files."
            )
        if self.owner is None:
            raise ValueError(
                "Rename the folder to discord-USERNAME-YYYYMMDD, with your Discord "
                "username, so that your own messages can be recognized."
            )
        self._find_partners(files)
        for path in files:
            yield self._load(path)

    def _find_partners(self, files: List[Path]) -> None:
        """Find out who the direct chats are with, which can be in several files."""
        people: Dict[str, Dict[str, dict]] = {}
        for path in files:
            if self._read_channel_type(path) != DIRECT:
                continue
            data = self._load(path)
            found = people.setdefault(str(data["channel"]["id"]), {})
            for message in dicts(data.get("messages")):
                author = message.get("author")
                if isinstance(author, dict) and author.get("name"):
                    found[self.identify(author)] = author
        for channel_id, found in people.items():
            others = [user for name, user in found.items() if name != self.owner]
            if len(others) > 1:
                raise ValueError(
                    f'"{self.owner}" is in the name of the folder, but isn\'t '
                    "one of the two people in a direct chat. Rename the folder to "
                    "discord-USERNAME-YYYYMMDD, with your Discord username."
                )
            if others:
                self.partners[channel_id] = others[0]

    @staticmethod
    def _read_channel_type(path: Path) -> Optional[str]:
        """Read the type of the channel, without the messages of a large server."""
        with path.open(encoding="utf-8-sig") as file:
            found = _CHANNEL_TYPE.search(file.read(20_000))
        return found[1] if found else None

    @staticmethod
    def _load(path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            data["channel"]["id"]
        except (ValueError, KeyError, TypeError):
            raise ValueError(
                f'"{path.name}" is damaged. Export this chat again, or remove the file.'
            ) from None
        return data

    def identify(self, user: dict) -> str:
        """Return the username, in the way that data packages from Discord have it."""
        name = self._normalize(str(user["name"]))
        discriminator = str(user.get("discriminator") or "0000")
        if user.get("isBot"):
            # A webhook can have the name of anybody
            if discriminator == "0000":
                return f"bot-{user.get('id')}"
        elif name == self.owner:
            return name
        return name if discriminator in ("0000", "0") else f"{name}#{discriminator}"

    def find_attachment(self, attachment: dict) -> Optional[Path]:
        """Return the file of an attachment, or None if it isn't in the export."""
        url = str(attachment.get("url") or "")
        if not url or is_link(attachment):
            return None
        # Relative to the JSON file, also if that was written on Windows
        path = self.folder / url.replace("\\", "/")
        inside = path.resolve().is_relative_to(self.folder.resolve())
        return path if inside and path.is_file() else None


def find_other_pictures(folder: Path) -> Dict[Path, str]:
    """Find the pictures that nobody sent, such as avatars. "Download assets" saves them.

    Returns:
        The kind of each one. Files that are an attachment as well are not included
    """
    found: Dict[Path, str] = {}
    sent = set()
    exports = ChatExports(folder, None)
    for path in find_files(folder):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue  # Processing says so
        for kind, url in _find_urls(data):
            file = exports.find_attachment({"url": url})
            if file and kind:
                found.setdefault(file, kind)
            elif file:
                sent.add(file)
    return {file: kind for file, kind in found.items() if file not in sent}


def _find_urls(data: Any, kind: str = PROFILE) -> Iterator[Tuple[Optional[str], str]]:
    """Return all links with their kind, which is None for attachments."""
    if isinstance(data, list):
        for item in data:
            yield from _find_urls(item, kind)
    elif isinstance(data, dict):
        for key, value in data.items():
            if key == "attachments":
                for attachment in dicts(value):
                    yield None, str(attachment.get("url") or "")
            elif isinstance(value, str) and key.lower().endswith("url"):
                yield kind, value
            else:
                yield from _find_urls(value, _KINDS.get(key, kind))


def is_link(attachment: dict) -> bool:
    """Whether an attachment was not downloaded with the messages."""
    return urlparse(str(attachment.get("url") or "")).scheme in ("http", "https")


def attachment_name(attachment: dict) -> str:
    """Return the original name of an attachment.

    Never a path, as the name comes from somebody else.
    """
    return PureWindowsPath(str(attachment.get("fileName") or "")).name or "file"


def message_parts(message: dict) -> List[dict]:
    """Return a message, and the one that is forwarded in it."""
    forwarded = message.get("forwardedMessage")
    return [message] + ([forwarded] if isinstance(forwarded, dict) else [])


def dicts(items: Any) -> List[dict]:
    """Return the usable items of a list, which may not be there."""
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
