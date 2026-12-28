"""Instagram processor for data exports (HTML format).

Supports both current (2023+) and legacy (pre-2023) export formats.

Key differences:
- Current: `your_instagram_activity/messages/inbox/`, sender in `<h2>`, timestamp without comma
- Legacy: `messages/inbox/`, sender in `<div>`, timestamp with comma after year
"""

import logging
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional, Union

from bs4 import BeautifulSoup, NavigableString, Tag

from viewer.db.enums import Platform, MessageType
from .base import BaseProcessor
from .instagram_ids import conversation_id as id_of_folder
from .instagram_ids import date_in_name, deleted_user_id
from .types import (
    NormalizedMessage,
    NormalizedConversation,
    MeIdentity,
    AttachmentRef,
    MISSING_TIMESTAMP,
)

logger = logging.getLogger(__name__)

# CSS class patterns for message structure (same in both formats)
SENDER_CLASSES = ["_3-95", "_2pim", "_a6-h", "_a6-i"]
CONTENT_CLASSES = ["_3-95", "_a6-p"]
TIMESTAMP_CLASSES = ["_3-94", "_a6-o"]
MESSAGE_CONTAINER_CLASSES = ["pam", "_3-95", "uiBoxWhite"]

AUDIO_EXTENSIONS = {".aac", ".m4a", ".mp3", ".ogg", ".opus", ".wav"}
MEDIA_EXTENSIONS = AUDIO_EXTENSIONS | {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".mp4", ".mov", ".webm",
}


def element_text(element: Tag) -> str:
    """
    Get the text of an element as a browser would show it.

    Unlike get_text(strip=True), keeps line breaks and the spaces around links.
    """
    parts = []
    for node in element.descendants:
        if isinstance(node, NavigableString):
            # Line breaks in the source are only spaces when shown
            parts.append(re.sub(r"[ \t\r\n\f]+", " ", node))
        elif node.name in ("br", "div", "p"):
            parts.append("\n")
    lines = [line.strip() for line in "".join(parts).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


class InstagramProcessor(BaseProcessor):
    """
    Processor for Instagram data exports (HTML format).

    Supports both export formats:

    Current Format (2023+):
    instagram-username-YYYYMMDD/
    └── your_instagram_activity/
        └── messages/
            ├── inbox/
            │   └── {conversation}/
            │       ├── message_1.html
            │       ├── photos/
            │       ├── videos/
            │       └── audio/
            ├── message_requests/
            └── ai_conversations/  # SKIP

    Legacy Format (pre-2023):
    instagram-username-YYYYMMDD/
    └── messages/
        ├── inbox/
        │   └── {conversation}/
        │       ├── message_1.html
        │       └── photos/
        ├── message_requests/
        └── chats.html
    """

    # Placeholder name Instagram uses for deleted accounts
    DELETED_USER_PLACEHOLDER = "instagram user"

    def __init__(self):
        super().__init__()
        # Cache: conversation_id -> deleted_user_id
        # All "Instagram User" in the same conversation are assumed to be the same person
        self._current_conversation_id: Optional[str] = None
        self._current_conversation_deleted_id: Optional[str] = None
        self._current_conversation_deleted_display: Optional[str] = None
        # Cached "me" identifiers for the current export
        self._me_username: Optional[str] = None
        self._me_display_name: Optional[str] = None

    @property
    def platform_name(self) -> str:
        return "Instagram"

    def _set_current_conversation(self, conversation_id: str) -> None:
        """Set the current conversation being processed.

        This resets the deleted user cache for each new conversation.
        In a DM, all "Instagram User" messages are from the same person.
        """
        if conversation_id != self._current_conversation_id:
            self._current_conversation_id = conversation_id
            self._current_conversation_deleted_id = None
            self._current_conversation_deleted_display = None

    def _make_unique_identifier(
        self,
        identifier: str,
        display_name: Optional[str] = None,
    ) -> tuple[str, str]:
        """
        Make an identifier unique for deleted users.

        Instagram shows "Instagram User" for all deleted accounts, but they
        are different people and should not be merged into one contact.

        Within the same conversation, all "Instagram User" instances are
        assumed to be the same person (especially important for DMs).
        Different conversations get different deleted user IDs.

        Args:
            identifier: Normalized identifier (e.g., "instagram user")
            display_name: Original display name from the export

        Returns:
            Tuple of (unique_identifier, display_name_to_use)
        """
        if identifier == self.DELETED_USER_PLACEHOLDER:
            # Check if we already have a deleted user ID for this conversation
            if self._current_conversation_deleted_id is not None:
                return (
                    self._current_conversation_deleted_id,
                    self._current_conversation_deleted_display,
                )

            # Named after the conversation, so that the next import finds the
            # same person and another export's deleted user stays separate
            unique_id = deleted_user_id(self._current_conversation_id)
            unique_display = "Deleted User"

            # Cache for subsequent encounters in this conversation
            self._current_conversation_deleted_id = unique_id
            self._current_conversation_deleted_display = unique_display

            return unique_id, unique_display

        # For normal users, return as-is
        return identifier, display_name or identifier

    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect Instagram export."""
        # Current format (2023+)
        inbox = path / "your_instagram_activity" / "messages" / "inbox"
        if inbox.exists() and inbox.is_dir():
            return True, 1.0

        # Legacy format (pre-2023)
        inbox = path / "messages" / "inbox"
        if inbox.exists() and inbox.is_dir():
            return True, 1.0

        return False, 0.0

    def estimate_count(self, path: Path) -> int:
        """Estimate message count."""
        inbox = self._get_inbox_path(path)
        if not inbox:
            return 0

        count = 0
        for conv_dir in inbox.iterdir():
            if not conv_dir.is_dir():
                continue

            for html_file in conv_dir.glob("message_*.html"):
                # Rough estimate: ~50 messages per HTML file
                count += 50

        return count

    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Get "me" identity from personal_information HTML files.

        The personal_information.html file contains both the username and display
        name for the account owner. This is more reliable than extracting from the
        folder name, especially for newer exports where messages use display names
        instead of usernames.

        Current format stores personal_information at:
            personal_information/personal_information/personal_information.html

        Legacy format stores it at:
            personal_information/personal_information.html
        """
        # This processor is shared, so forget the previous export's owner
        self._me_username = None
        self._me_display_name = None

        # Try to extract from personal_information HTML (most reliable)
        me_info = self._extract_me_from_personal_info(path)

        if me_info:
            username, display_name = me_info
            # Cache both for use during message parsing
            self._me_username = username
            self._me_display_name = display_name
            logger.info(
                f"Found 'me' identity from personal_information: "
                f"username={username}, display_name={display_name}"
            )
            # Return MeIdentity with display_name so it can be registered
            # as an alias for "me" in the identity resolver
            return MeIdentity(
                platform=Platform.INSTAGRAM,
                identifier=username,
                display_name=display_name,
            )

        # Fallback: extract username from folder name
        folder_name = path.name
        match = re.match(r"instagram-([^-]+)-\d+", folder_name, re.IGNORECASE)

        if match:
            username = self._normalize_username(match.group(1))
            self._me_username = username
            logger.info(f"Found 'me' identity from folder name: username={username}")
            return MeIdentity(
                platform=Platform.INSTAGRAM,
                identifier=username,
            )

        # Try other patterns: instagram_{username}_{date}
        match = re.match(r"instagram_([^_]+)_\d+", folder_name, re.IGNORECASE)
        if match:
            username = self._normalize_username(match.group(1))
            self._me_username = username
            return MeIdentity(
                platform=Platform.INSTAGRAM,
                identifier=username,
            )

        return None

    def _extract_me_from_personal_info(
        self, path: Path
    ) -> Optional[tuple[str, Optional[str]]]:
        """Extract username and display name from personal_information.html.

        Returns:
            Tuple of (username, display_name) if found, None otherwise.
            display_name may be None if not present in the export.
        """
        # Possible paths for personal_information.html
        candidates = [
            # Current format (2023+)
            path
            / "personal_information"
            / "personal_information"
            / "personal_information.html",
            # Legacy format
            path / "personal_information" / "personal_information.html",
        ]

        for info_path in candidates:
            if not info_path.exists():
                continue

            try:
                soup = BeautifulSoup(
                    info_path.read_text(encoding="utf-8"), "html.parser"
                )

                username = None
                display_name = None

                # Find all table cells with class "_a6_q" which contain labels
                # Structure: <td class="_a6_q">Label<div><div>Value</div></div></td>
                for td in soup.find_all("td", class_="_a6_q"):
                    # Get the label text (direct text content of td, not nested divs)
                    label_text = ""
                    for child in td.children:
                        if isinstance(child, str):
                            label_text += child.strip()
                        elif hasattr(child, "name") and child.name != "div":
                            label_text += child.get_text(strip=True)
                        else:
                            # Stop at the first div (which contains the value)
                            break

                    label_text = label_text.strip().lower()

                    # Get the value from nested div
                    value_div = td.find("div")
                    if value_div:
                        inner_div = value_div.find("div")
                        value = inner_div.get_text(strip=True) if inner_div else None
                    else:
                        value = None

                    if not value:
                        continue

                    if label_text == "username":
                        username = self._normalize_username(value)
                    elif label_text == "name":
                        # Store the display name normalized for comparison
                        display_name = self._normalize_username(value)

                if username:
                    return (username, display_name)

            except Exception as e:
                logger.warning(f"Failed to parse personal_information from {info_path}: {e}")

        return None

    def extract(
        self, path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract from Instagram export."""
        inbox = self._get_inbox_path(path)

        if not inbox:
            logger.error(f"No Instagram inbox found in {path}")
            return

        me_identity = self.get_me_identity(path)
        me_username = me_identity.identifier if me_identity else None

        logger.info(
            f"Processing Instagram export as {'current' if self._is_current_format(path) else 'legacy'} format"
        )
        logger.info(f"Me identity: {me_username}")

        # Process regular inbox
        yield from self._process_folder(inbox, me_username)

        # Process message requests (same structure as inbox)
        message_requests = inbox.parent / "message_requests"
        if message_requests.exists():
            yield from self._process_folder(message_requests, me_username)

    def _message_folders(self, path: Path) -> list[Path]:
        """Get the folders that hold conversations."""
        inbox = self._get_inbox_path(path)
        if not inbox:
            return []
        folders = (inbox, inbox.parent / "message_requests")
        return [folder for folder in folders if folder.is_dir()]

    def conversation_ids(self, path: Path) -> set[str]:
        """Get the IDs of all conversations in an export, without reading them."""
        return {
            id_of_folder(conv_dir.name)
            for folder in self._message_folders(path)
            for conv_dir in folder.iterdir()
            if conv_dir.is_dir()
        }

    def exported_at(self, path: Path) -> str:
        """
        Tell when an export was made, to know which of two has the newer names.

        This is the date in the folder's name or, without one, the date of the
        newest message. Copying an export changes the dates of its files.
        """
        named = date_in_name(path.name)
        if named:
            return named
        newest = ""
        for folder in self._message_folders(path):
            # The first message of the first file is the newest one
            for html_file in folder.glob("*/message_1.html"):
                html = html_file.read_text(encoding="utf-8", errors="replace")
                for text in re.findall(
                    r">\s*([A-Z][a-z]+ \d{1,2}, \d{4},? \d{1,2}:\d{2}[^<]*)<", html
                ):
                    timestamp = self._try_parse_timestamp(text)
                    if timestamp:
                        newest = max(newest, timestamp.isoformat())
                        break
        return newest

    def _is_current_format(self, path: Path) -> bool:
        """Check if export uses current (2023+) format."""
        return (path / "your_instagram_activity" / "messages" / "inbox").exists()

    def _get_inbox_path(self, path: Path) -> Optional[Path]:
        """Get inbox directory path."""
        # Current format (2023+)
        inbox = path / "your_instagram_activity" / "messages" / "inbox"
        if inbox.exists():
            return inbox

        # Legacy format (pre-2023)
        inbox = path / "messages" / "inbox"
        if inbox.exists():
            return inbox

        return None

    def _process_folder(
        self,
        folder: Path,
        me_username: Optional[str],
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Process a conversation folder (inbox or message_requests)."""
        for conv_dir in sorted(folder.iterdir()):
            if not conv_dir.is_dir():
                continue

            # Skip AI conversations
            if "ai_conversation" in conv_dir.name.lower():
                continue

            conv_id = id_of_folder(conv_dir.name)

            # Find all HTML files
            html_files = sorted(
                conv_dir.glob("message_*.html"), key=self._html_file_number
            )
            if not html_files:
                continue

            # Set current conversation context for deleted user caching
            # All "Instagram User" in the same conversation are the same person
            self._set_current_conversation(conv_id)

            # Parse first HTML file to get conversation info
            conv_info = self._parse_conversation_info(html_files[0], me_username)

            # Yield conversation
            yield NormalizedConversation(
                platform=Platform.INSTAGRAM,
                platform_id=conv_id,
                name=conv_info.get("title") if conv_info.get("is_group") else None,
                is_group=conv_info.get("is_group", False),
                participant_identifiers=conv_info.get("participants", []),
                participant_display_names=conv_info.get(
                    "participant_display_names", {}
                ),
            )

            # Yield messages from all HTML files. Dates only go down to the
            # minute, so number identical messages to keep them apart.
            occurrences: Counter[str] = Counter()
            for html_file in html_files:
                for msg in self._extract_messages(
                    html_file, conv_dir, conv_id, me_username
                ):
                    canonical_id = msg.generate_canonical_id()
                    occurrences[canonical_id] += 1
                    if occurrences[canonical_id] > 1:
                        msg.raw_metadata["occurrence"] = occurrences[canonical_id]
                    yield msg

    @staticmethod
    def _html_file_number(html_file: Path) -> tuple[int, str]:
        """Sort key that puts message_2.html before message_10.html."""
        match = re.search(r"(\d+)", html_file.stem)
        return (int(match.group(1)) if match else 0, html_file.name)

    def _parse_conversation_info(
        self, html_path: Path, me_username: Optional[str] = None
    ) -> dict:
        """Parse conversation metadata from HTML.

        For direct conversations, the <title> tag contains the other person's name.
        For group chats, there's a "Participants:" header listing all participants.

        Args:
            html_path: Path to the HTML file
            me_username: The current user's username (to exclude from participants)
        """
        info = {
            "title": None,
            "is_group": False,
            "participants": [],
            "participant_display_names": {},  # Map identifier -> display_name
        }

        try:
            soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")

            # Get title from <title> tag
            title_tag = soup.find("title")
            if title_tag:
                info["title"] = title_tag.get_text(strip=True)

            # Check for participants header (indicates group chat)
            # Format: "Participants: name1, name2 and name3"
            # Check both <h2> (current) and <div> (legacy) elements
            # IMPORTANT: Use elem.string to get ONLY the direct text content,
            # not get_text() which includes all descendant text (like messages)
            for elem in soup.find_all(["h2", "div"]):
                # elem.string returns the single text child if there is one
                # This properly isolates the "Participants: ..." text from message content
                text = elem.string
                if text and text.strip().startswith("Participants:"):
                    info["is_group"] = True
                    # Parse participant names
                    participants_text = text.strip()[len("Participants:") :].strip()
                    # Split by comma, and "and" before the last name only:
                    # names can contain "and" themselves
                    parts = re.split(r",\s*", participants_text)
                    parts[-1:] = re.split(r"\s+and\s+(?!.*\s+and\s+)", parts[-1])

                    for p in parts:
                        p = p.strip()
                        if not p:
                            continue
                        normalized = self._normalize_username(p)
                        # Make deleted users unique
                        unique_id, display_name = self._make_unique_identifier(
                            normalized, p
                        )
                        info["participants"].append(unique_id)
                        info["participant_display_names"][unique_id] = display_name
                    break

            # For direct conversations (not group), use the title as the other participant
            # This ensures we capture the other person's identity even if their messages
            # weren't included in the export
            if not info["is_group"] and info["title"]:
                title_normalized = self._normalize_username(info["title"])
                # Don't add if it's the user's own username
                if title_normalized and title_normalized != me_username:
                    # Make deleted users unique
                    unique_id, display_name = self._make_unique_identifier(
                        title_normalized, info["title"]
                    )
                    info["participants"] = [unique_id]
                    info["participant_display_names"][unique_id] = display_name

        except Exception as e:
            logger.warning(f"Failed to parse conversation info from {html_path}: {e}")

        return info

    def _extract_messages(
        self,
        html_path: Path,
        conv_dir: Path,
        conversation_id: str,
        me_username: Optional[str],
    ) -> Iterator[NormalizedMessage]:
        """Extract messages from an HTML file.

        Also extracts inline reactions and yields them as separate REACTION messages.
        """
        try:
            soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
        except Exception as e:
            logger.error(f"Failed to parse {html_path}: {e}")
            return

        # Find message containers
        # CSS class: pam _3-95 _2ph- _a6-g uiBoxWhite noborder
        containers = soup.find_all(
            "div",
            class_=lambda c: c and all(cls in c for cls in MESSAGE_CONTAINER_CLASSES),
        )

        for container in containers:
            try:
                msg = self._parse_message_container(
                    container, conv_dir, conversation_id, me_username
                )
                if msg:
                    yield msg

                    # Yield inline reactions as separate REACTION messages
                    # These are already extracted and stored in raw_metadata
                    inline_reactions = msg.raw_metadata.get("inline_reactions", [])

                    for reaction_info in inline_reactions:
                        reactor = reaction_info["reactor"]
                        emoji = reaction_info["emoji"]
                        ts_str = reaction_info.get("timestamp")
                        reaction_ts = (
                            datetime.fromisoformat(ts_str) if ts_str else msg.timestamp
                        )

                        # Check if reaction is from me
                        # Use _is_sender_me to check both username and display name
                        reactor_is_me = self._is_sender_me(reactor, me_username)

                        # Yield each reaction as a separate REACTION message
                        yield NormalizedMessage(
                            platform=Platform.INSTAGRAM,
                            platform_id=None,
                            conversation_id=conversation_id,
                            sender_identifier=reactor,
                            timestamp=reaction_ts,
                            message_type=MessageType.REACTION,
                            text=None,
                            is_from_me=reactor_is_me,
                            attachments=[],
                            reaction_type=f"emoji:{emoji}",
                            # Note: reaction_target_id would require message IDs
                            # Instagram exports don't have them, so we store context
                            raw_metadata={
                                "reaction_context": msg.text[:50] if msg.text else None,
                                "parent_timestamp": msg.timestamp.isoformat(),
                            },
                        )
            except Exception as e:
                logger.warning(f"Failed to parse message container: {e}")

    def _parse_message_container(
        self,
        container: Tag,
        conv_dir: Path,
        conversation_id: str,
        me_username: Optional[str],
    ) -> Optional[NormalizedMessage]:
        """Parse a single message container.

        Handles both current format (sender in <h2>) and legacy format (sender in <div>).
        Inline reactions are extracted separately but stored in raw_metadata for aggregation.
        """
        # Skip metadata containers that aren't actual messages
        # These include "Participants:" header and "Group Invite Link: On" blocks
        # They use the same CSS classes as messages but have no timestamp
        timestamp_div = container.find(
            "div", class_=lambda c: c and all(cls in c for cls in TIMESTAMP_CLASSES)
        )
        if not timestamp_div:
            return None

        # Get sender - check both <h2> (current format) and <div> (legacy format)
        sender_elem = self._find_sender_element(container)
        if not sender_elem:
            return None

        sender = sender_elem.get_text(strip=True)
        if not sender:
            return None

        # Normalize sender and make unique for deleted users
        sender_normalized = self._normalize_username(sender)
        sender_identifier, sender_display_name = self._make_unique_identifier(
            sender_normalized, sender
        )

        # Get content div
        content_div = container.find(
            "div", class_=lambda c: c and all(cls in c for cls in CONTENT_CLASSES)
        )

        # Extract shared content (story/post/reel) metadata first
        shared_content = self._extract_shared_content(content_div)

        # Get text content (excludes reaction elements and shared content)
        # placeholder_type is set if text was Instagram placeholder for deleted content
        text, placeholder_type = self._extract_text_content(
            content_div, exclude_shared_content=True
        )

        # Get timestamp (timestamp_div was already found above)
        timestamp_str = timestamp_div.get_text(strip=True)
        timestamp = self._parse_timestamp(timestamp_str)

        # Determine if from me
        # Compare against both username AND display name since exports may use either
        # - Legacy format uses username in messages
        # - Current format (2023+) uses display name in messages
        is_from_me = self._is_sender_me(sender_normalized, me_username)

        # Determine message type
        msg_type = self._determine_message_type(container, content_div, text)

        # Get attachments
        attachments = (
            self._get_attachments(content_div, conv_dir) if content_div else []
        )

        # Extract inline reactions EARLY - needed to detect deleted shared content
        # This allows the frontend to display reactions as ReactionSummary
        inline_reactions = self._extract_inline_reactions(content_div, timestamp)

        # Handle empty messages - these represent deleted/expired content
        # Track the unavailable content type for accurate UI display:
        # - "story" = we know it was a story (from placeholder text)
        # - "attachment" = we know it was a post/reel/media (from placeholder text)
        # - "unknown" = could be any message type (no signal available)
        unavailable_type = None

        if msg_type == MessageType.UNKNOWN and not text and not attachments:
            # Empty message with no detected content
            msg_type = MessageType.UNAVAILABLE_CONTENT
            unavailable_type = "unknown"

        # Handle placeholder-only messages (deleted/expired shared content)
        # These have placeholder text like "sent an attachment" or "shared a story"
        # but NO actual Instagram link (the content has been deleted)
        if placeholder_type and msg_type == MessageType.TEXT and not attachments:
            # Check if there's an actual Instagram link (not deleted)
            has_instagram_link = False
            if content_div:
                for a_tag in content_div.find_all("a", target="_blank"):
                    href = a_tag.get("href", "")
                    if "instagram.com" in href:
                        has_instagram_link = True
                        break

            if not has_instagram_link:
                # This is deleted shared content - we know the type from placeholder
                msg_type = MessageType.UNAVAILABLE_CONTENT
                unavailable_type = placeholder_type  # "story" or "attachment"

        # Final check: TEXT messages that ended up with no content
        # This catches edge cases where type detection saw reaction text
        if msg_type == MessageType.TEXT and not text and not attachments:
            msg_type = MessageType.UNAVAILABLE_CONTENT
            unavailable_type = "unknown"

        # Handle standalone reaction messages (e.g., "Liked a message")
        reaction_type = None
        if msg_type == MessageType.REACTION:
            reaction_type = self._parse_reaction(text)
            text = None  # Don't store reaction text as message content

        # Build raw_metadata
        raw_metadata = {
            "sender_display_name": sender_display_name,
        }

        # Store shared content metadata for frontend display
        if shared_content:
            # Mark if this is just a share (no reply text) vs a reply to shared content
            # Frontend uses this to show "Shared a reel" vs "Replied to reel"
            shared_content["is_share_only"] = not bool(text)
            raw_metadata["shared_content"] = shared_content

        # Store unavailable content type for frontend display
        if unavailable_type:
            raw_metadata["unavailable_type"] = unavailable_type

        # Store inline reactions in metadata for aggregation
        if inline_reactions:
            raw_metadata["inline_reactions"] = [
                {
                    "reactor": reactor,
                    "emoji": emoji,
                    "timestamp": ts.isoformat() if ts else None,
                }
                for reactor, emoji, ts in inline_reactions
            ]

        return NormalizedMessage(
            platform=Platform.INSTAGRAM,
            platform_id=None,  # Instagram doesn't have native message IDs in export
            conversation_id=conversation_id,
            sender_identifier=sender_identifier,
            timestamp=timestamp,
            message_type=msg_type,
            text=text if msg_type != MessageType.REACTION else None,
            is_from_me=is_from_me,
            attachments=attachments,
            reaction_type=reaction_type,
            raw_metadata=raw_metadata,
        )

    def _is_sender_me(
        self, sender_normalized: str, me_username: Optional[str]
    ) -> bool:
        """Check if a sender is "me" by comparing against username AND display name.

        The current Instagram format (2023+) uses display names in messages, while
        the export folder and personal_information contain the username. This method
        checks both to ensure correct "me" detection regardless of export format.

        Args:
            sender_normalized: The normalized sender identifier from the message
            me_username: The normalized username (from get_me_identity)

        Returns:
            True if the sender is "me", False otherwise
        """
        if not sender_normalized:
            return False

        # Check against username (works for legacy format)
        if me_username and sender_normalized == me_username:
            return True

        # Check against cached display name (works for current format)
        if self._me_display_name and sender_normalized == self._me_display_name:
            return True

        return False

    def _find_sender_element(self, container: Tag) -> Optional[Tag]:
        """Find the sender element in a message container.

        Current format uses <h2>, legacy format uses <div> with the same CSS classes.
        """
        # Try <h2> first (current format)
        sender_elem = container.find(
            "h2", class_=lambda c: c and all(cls in c for cls in SENDER_CLASSES)
        )

        if sender_elem:
            return sender_elem

        # Try <div> (legacy format) - find first div matching sender classes
        # We need to be careful to not match content divs
        for div in container.find_all("div", recursive=False):
            classes = div.get("class", [])
            if classes and all(cls in classes for cls in SENDER_CLASSES):
                return div

        # Also check nested structure
        sender_elem = container.find(
            "div", class_=lambda c: c and all(cls in c for cls in SENDER_CLASSES)
        )

        return sender_elem

    def _extract_shared_content(self, content_div: Optional[Tag]) -> Optional[dict]:
        """Extract shared content (story/post) metadata from message.

        Instagram message structure for shared content:
        <div>
          <div></div>                    <!-- empty -->
          <div>REPLY_TEXT</div>          <!-- user's reply (may be empty) -->
          <div>                          <!-- shared content container -->
            <div>
              <div>CAPTION</div>         <!-- post caption (posts only) -->
              <div>POSTER</div>          <!-- original poster (posts only) -->
              <div><a>URL</a></div>      <!-- link to story/post -->
            </div>
          </div>
          <div></div>                    <!-- empty or reactions -->
        </div>

        Returns dict with:
        - type: "story" | "post" | "reel"
        - url: the Instagram URL
        - caption: post caption (posts only)
        - original_poster: who posted it (posts only)
        """
        if not content_div:
            return None

        # Find links to Instagram content
        for link in content_div.find_all("a", target="_blank"):
            href = link.get("href", "")

            # Check if it's a story link
            if "instagram.com/stories/" in href or "/stories/" in href:
                return {
                    "type": "story",
                    "url": href,
                }

            # Check if it's a post or reel link
            # Both have same HTML structure: <div><div>caption</div><div>poster</div><div><a>url</a></div></div>
            is_post = "instagram.com/p/" in href or "/p/" in href
            is_reel = "/reel/" in href
            
            if is_post or is_reel:
                content_type = "reel" if is_reel else "post"
                
                # Try to extract caption and poster from sibling divs
                # Structure: <div><div>caption</div><div>poster</div><div><a>url</a></div></div>
                # Or without caption: <div><div>poster</div><div><a>url</a></div></div>
                parent = link.parent  # The div containing the link
                if parent:
                    grandparent = parent.parent  # The div containing all post info
                    if grandparent:
                        children = list(grandparent.find_all("div", recursive=False))
                        
                        # Collect all text elements before the link
                        texts = []
                        for child in children:
                            if child.find("a"):
                                # This is the link div, stop here
                                break
                            child_text = child.get_text(strip=True)
                            if child_text:
                                texts.append(child_text)

                        # Determine caption and poster based on count:
                        # - 2 texts: first is caption, second is poster
                        # - 1 text: it's the poster (no caption)
                        # - 0 texts: neither available
                        caption = None
                        poster = None
                        if len(texts) >= 2:
                            caption = texts[0]
                            poster = texts[1]
                        elif len(texts) == 1:
                            poster = texts[0]

                        return {
                            "type": content_type,
                            "url": href,
                            "caption": caption,
                            "original_poster": poster,
                        }

                return {
                    "type": content_type,
                    "url": href,
                }

        return None

    def _extract_text_content(
        self, content_div: Optional[Tag], exclude_shared_content: bool = True
    ) -> tuple[Optional[str], Optional[str]]:
        """Extract text content from the message content div.

        Excludes reaction elements (<ul class="_a6-q">) which are handled separately.
        When exclude_shared_content=True, also excludes shared post/story content
        to get only the user's reply text.

        Handles both cases:
        - Text and reactions in separate sibling divs
        - Text and reactions in the same div

        Returns:
            Tuple of (text, placeholder_type).
            placeholder_type is set if the text was Instagram placeholder text.
        """
        if not content_div:
            return None, None

        # Find the wrapper div that contains the message structure
        wrapper = content_div.find("div", recursive=False)
        if not wrapper:
            return None, None

        # Get direct child divs of the wrapper
        child_divs = list(wrapper.find_all("div", recursive=False))

        # The structure is typically:
        # [0]: empty div
        # [1]: reply text div
        # [2]: shared content div (optional, contains links)
        # [3]: empty div or reactions div

        # Find the reply text - it's typically the second div and should NOT contain links
        for div in child_divs:
            # Skip empty divs
            div_text = element_text(div)
            if not div_text:
                continue

            # Skip divs with media
            if div.find(["img", "video", "audio"]):
                continue

            # Check if this div contains an Instagram shared content link
            # Only Instagram links (stories, posts, reels) count as "shared content"
            # Regular messages with external URLs should NOT be skipped
            has_instagram_link = False
            for link in div.find_all("a"):
                href = link.get("href", "")
                if "instagram.com" in href:
                    has_instagram_link = True
                    break

            # Check if this div contains reactions
            has_reactions = div.find("ul", class_="_a6-q") is not None

            if has_reactions:
                # Extract text excluding reaction list
                text_parts = []
                for child in div.children:
                    if hasattr(child, "name") and child.name is not None:
                        if child.name == "ul" and "_a6-q" in child.get("class", []):
                            continue
                        # Skip nested divs with Instagram links (shared content)
                        # But keep divs with regular external URLs
                        if exclude_shared_content and child.find("a"):
                            child_has_ig_link = any(
                                "instagram.com" in a.get("href", "")
                                for a in child.find_all("a")
                            )
                            if child_has_ig_link:
                                continue
                        nested_reactions = (
                            child.find("ul", class_="_a6-q")
                            if hasattr(child, "find")
                            else None
                        )
                        if not nested_reactions:
                            if child.name == "br":
                                text_parts.append("\n")
                                continue
                            child_text = element_text(child)
                            if child_text:
                                text_parts.append(child_text)
                    else:
                        stripped = str(child).strip()
                        if stripped:
                            text_parts.append(stripped)
                text = re.sub(r" ?\n ?", "\n", " ".join(text_parts)).strip() or None
                # Filter out Instagram's placeholder text for shares
                return self._filter_placeholder_text(text)

            # If excluding shared content and this div has an Instagram link, skip it
            # Messages with external URLs (like spam links) should NOT be skipped
            if exclude_shared_content and has_instagram_link:
                continue

            # This is a text-only div - return its content
            # Filter out Instagram's placeholder text for shares
            return self._filter_placeholder_text(div_text)

        return None, None

    def _filter_placeholder_text(
        self, text: Optional[str]
    ) -> tuple[Optional[str], Optional[str]]:
        """Filter out Instagram's auto-generated placeholder text.

        Instagram uses placeholder text when shared content is deleted/expired:
        - "{username} sent an attachment." - for deleted posts/reels/media
        - "{username} shared a story." - for expired/deleted stories

        This is not user-written content and should be filtered out.

        Returns:
            Tuple of (filtered_text, placeholder_type).
            placeholder_type is 'attachment' or 'story' if detected, None otherwise.
        """
        if not text:
            return None, None

        # Pattern: "{name} sent an attachment." (case-insensitive)
        # The name can be any display name, so we match the suffix
        if re.match(r".+\s+sent an attachment\.?$", text, re.IGNORECASE):
            return None, "attachment"

        # Pattern: "{name} shared a story." (case-insensitive)
        if re.match(r".+\s+shared a story\.?$", text, re.IGNORECASE):
            return None, "story"

        return text, None

    def _determine_message_type(
        self, container: Tag, content_div: Optional[Tag], text: Optional[str]
    ) -> MessageType:
        """Determine message type from container content."""
        if not content_div:
            return MessageType.UNKNOWN

        # Voice messages are <audio>, or <video> with a file from audio/
        media = container.find_all(["img", "video", "audio"])
        if media:
            is_audio = all(
                elem.name == "audio"
                or (elem.name == "video" and "audio/" in elem.get("src", ""))
                for elem in media
            )
            return MessageType.AUDIO if is_audio else MessageType.MEDIA

        # Check for reactions
        if text:
            if text == "Liked a message":
                return MessageType.REACTION
            if re.match(r"Reacted .+ to your message", text):
                return MessageType.REACTION
            if text.startswith("Reacted ") and " to " in text:
                return MessageType.REACTION

        # Check for shares (stories, reels, posts)
        if text:
            if "instagram.com/stories/" in text or "/reel/" in text:
                return MessageType.SHARE

        # Check for link shares
        for a_tag in content_div.find_all("a", target="_blank"):
            href = a_tag.get("href", "")
            if "instagram.com" in href and (
                "/stories/" in href or "/reel/" in href or "/p/" in href
            ):
                return MessageType.SHARE

        # Check for empty content (deleted/unsupported)
        if not text:
            # Check if it's truly empty or has media we missed
            all_text = content_div.get_text(strip=True)
            if not all_text:
                return MessageType.UNKNOWN

        return MessageType.TEXT

    def _parse_reaction(self, text: Optional[str]) -> str:
        """Parse reaction type from message text."""
        if not text:
            return "unknown"

        if text == "Liked a message":
            return "love"

        # "Reacted X to your message" or similar
        match = re.search(r"Reacted (.+?) to", text)
        if match:
            emoji = match.group(1).strip()
            return f"emoji:{emoji}"

        return "unknown"

    def _extract_inline_reactions(
        self,
        content_div: Optional[Tag],
        parent_timestamp: datetime,
    ) -> list[tuple[str, str, Optional[datetime]]]:
        """Extract inline reactions from a message's content div.

        Instagram inline reactions appear in two formats:

        Format 1 (older exports):
        <ul class="_a6-q">
          <li>emoji username</li>
        </ul>

        Format 2 (newer exports with timestamps):
        <ul class="_a6-q">
          <li><span>emoji username<span> (timestamp)</span></span></li>
        </ul>

        Returns list of (reactor_username, emoji, reaction_timestamp) tuples.
        """
        reactions = []

        if not content_div:
            return reactions

        # Find reaction lists
        for ul in content_div.find_all("ul", class_="_a6-q"):
            for li in ul.find_all("li"):
                # Try to get text from span first (newer format), fallback to li directly
                span = li.find("span")
                if span:
                    full_text = span.get_text(strip=True)
                else:
                    # Older format: text directly in <li>
                    full_text = li.get_text(strip=True)

                if not full_text:
                    continue

                # Parse the reaction
                # Format: "emoji username" or "emoji username (timestamp)"
                # The emoji is typically first character(s), followed by username

                # Extract timestamp if present (in parentheses at the end)
                # Be careful: usernames like "Ava (❀◠‿◠)" have parentheses too!
                # Only strip if the content looks like a real timestamp (contains digits)
                reaction_timestamp = None
                timestamp_match = re.search(r"\(([^)]+)\)$", full_text)
                if timestamp_match:
                    ts_str = timestamp_match.group(1)
                    # Only treat as timestamp if it contains digits (dates have numbers)
                    # This prevents stripping emoji-containing usernames like "(❀◠‿◠)"
                    if any(c.isdigit() for c in ts_str):
                        reaction_timestamp = self._try_parse_timestamp(ts_str)
                    if reaction_timestamp:
                        # Remove timestamp from text for parsing
                        full_text = full_text[: timestamp_match.start()].strip()

                # Now parse emoji and username
                # Emoji is typically at the start (1-2 unicode chars)
                # Username follows
                emoji, username = self._parse_reaction_text(full_text)

                if emoji and username:
                    # Normalize and make unique for deleted users
                    normalized = self._normalize_username(username)
                    unique_reactor, _ = self._make_unique_identifier(
                        normalized, username
                    )
                    reactions.append(
                        (
                            unique_reactor,
                            emoji,
                            reaction_timestamp or parent_timestamp,
                        )
                    )

        # Deduplicate reactions (same reactor + same emoji = one reaction)
        # Keep the first occurrence (which has the earliest timestamp if any)
        seen = set()
        unique_reactions = []
        for reactor, emoji, ts in reactions:
            key = (reactor, emoji)
            if key not in seen:
                seen.add(key)
                unique_reactions.append((reactor, emoji, ts))

        return unique_reactions

    def _parse_reaction_text(self, text: str) -> tuple[Optional[str], Optional[str]]:
        """Parse emoji and username from reaction text like 'emoji username'.

        Returns (emoji, username) tuple.
        """
        if not text:
            return None, None

        # Common emoji patterns - they're typically at the start
        # This handles single emoji, multi-codepoint emoji, etc.
        # Find where the emoji ends and username begins

        # Try to find emoji at start using regex for emoji pattern
        # Emoji are typically in specific Unicode ranges, and may be followed by
        # variation selectors (U+FE0F for emoji-style, U+FE0E for text-style)
        # or zero-width joiners (U+200D) for composite emoji
        emoji_pattern = re.compile(
            r"^(["
            r"\U0001F300-\U0001F9FF"  # Misc Symbols and Pictographs, Emoticons, etc.
            r"\U00002000-\U000027BF"  # General punctuation, Misc symbols (includes !!, etc.)
            r"\U0001FA00-\U0001FAFF"  # Chess, extended-A
            r"\U00002300-\U000023FF"  # Misc Technical
            r"\U0001F600-\U0001F64F"  # Emoticons
            r"\U0001F680-\U0001F6FF"  # Transport and Map
            r"\U0001F1E0-\U0001F1FF"  # Flags
            r"\uFE0F\uFE0E"  # Variation selectors (capture as part of emoji)
            r"\u200D"  # Zero-width joiner (for composite emoji)
            r"]+)"
        )

        match = emoji_pattern.match(text)
        if match:
            emoji = match.group(1)
            username = text[match.end() :].strip()
            return emoji, username

        # Fallback: first character is emoji, rest is username
        if len(text) > 1:
            # Check if first char is likely an emoji (not alphanumeric)
            first_char = text[0]
            if not first_char.isalnum() and not first_char.isspace():
                return first_char, text[1:].strip()

        return None, None

    def _get_attachments(self, content_div: Tag, conv_dir: Path) -> list[AttachmentRef]:
        """Get attachments from message container."""
        attachments = []

        if not content_div:
            return attachments

        # Images
        for img in content_div.find_all("img"):
            src = img.get("src", "")
            if src and not src.startswith("data:"):
                source_path = self._resolve_media_path(src, conv_dir)
                if source_path:
                    attachments.append(
                        AttachmentRef(
                            source_path=source_path,
                            original_filename=source_path.name,
                            mime_type=self._guess_mime_type(source_path),
                        )
                    )

        # Videos
        for video in content_div.find_all("video"):
            src = video.get("src", "")
            if src:
                source_path = self._resolve_media_path(src, conv_dir)
                if source_path:
                    # Determine if it's audio or video based on path
                    is_audio = "audio/" in src
                    attachments.append(
                        AttachmentRef(
                            source_path=source_path,
                            original_filename=source_path.name,
                            mime_type="audio/mp4" if is_audio else "video/mp4",
                        )
                    )

        # Audio (voice messages stored as MP4)
        for audio in content_div.find_all("audio"):
            src = audio.get("src", "")
            if src:
                source_path = self._resolve_media_path(src, conv_dir)
                if source_path:
                    attachments.append(
                        AttachmentRef(
                            source_path=source_path,
                            original_filename=source_path.name,
                            mime_type="audio/mp4",
                        )
                    )

        # Also check <a> tags that might link to media
        for a_tag in content_div.find_all("a"):
            href = a_tag.get("href", "")
            if href and not href.startswith(("http://", "https://")):
                # Local file reference
                ext = Path(href).suffix.lower()
                if ext in MEDIA_EXTENSIONS:
                    source_path = self._resolve_media_path(href, conv_dir)
                    if source_path and source_path not in [
                        a.source_path for a in attachments
                    ]:
                        attachments.append(
                            AttachmentRef(
                                source_path=source_path,
                                original_filename=source_path.name,
                                mime_type=self._guess_mime_type(source_path),
                            )
                        )

        return attachments

    def _resolve_media_path(self, src: str, conv_dir: Path) -> Optional[Path]:
        """
        Resolve media path from src attribute.

        Returns the path a missing file should have had, so that it shows up
        as missing. Returns None for files that were never in the export.
        """
        if not src:
            return None

        # Skip CDN URLs - these are remote resources, not local files
        # Instagram exports sometimes include CDN URLs with query params like:
        # "photos/file.jpg?ccb=1-7&_nc_sid=..." which are not downloadable
        if src.startswith(("http://", "https://", "data:")):
            return None

        # Strip query parameters from URLs that look like local paths with CDN params
        # e.g., "photos/file.jpg?ccb=1-7&..." -> "photos/file.jpg"
        if "?" in src:
            src = src.split("?")[0]

        # Handle various path formats
        # Could be: photos/123.jpg, videos/123.mp4, or full relative path

        # Try direct path from conversation directory
        direct_path = conv_dir / src
        if direct_path.exists():
            return direct_path

        # Try just the filename in various subdirs
        filename = Path(src).name
        for subdir in ["photos", "videos", "audio", ""]:
            check_path = conv_dir / subdir / filename if subdir else conv_dir / filename
            if check_path.exists():
                return check_path

        # Try stripping any leading path components
        if "/" in src:
            # Get just the filename and subdir
            parts = src.split("/")
            for i in range(len(parts)):
                partial = "/".join(parts[i:])
                check_path = conv_dir / partial
                if check_path.exists():
                    return check_path

        # Keep the photos/, videos/ or audio/ folder, which src may have
        # behind the conversation's own path
        return conv_dir.joinpath(*Path(src).parts[-2:])

    def _parse_timestamp(self, ts_str: str) -> datetime:
        """Parse Instagram timestamp, or use a fixed date if it has none."""
        timestamp = self._try_parse_timestamp(ts_str)
        if timestamp is None:
            logger.warning(f"Failed to parse timestamp: {ts_str!r}")
            return MISSING_TIMESTAMP
        return timestamp

    def _try_parse_timestamp(self, ts_str: Optional[str]) -> Optional[datetime]:
        """Parse Instagram timestamp (assume UTC), or return None if it is not one.

        Current format: "Sep 22, 2017 6:33 am" (no comma after year)
        Legacy format: "Sep 22, 2017, 6:33 AM" (comma after year, uppercase AM/PM)
        """
        # Any kind of space may precede AM/PM
        ts_normalized = " ".join((ts_str or "").split())

        # Try multiple formats to handle both current and legacy
        formats = [
            # Current format (no comma after year)
            "%b %d, %Y %I:%M %p",  # "Sep 22, 2017 6:33 am"
            "%B %d, %Y %I:%M %p",  # "September 22, 2017 6:33 am"
            "%b %d, %Y %I:%M:%S %p",  # With seconds
            "%B %d, %Y %I:%M:%S %p",  # With seconds, full month
            # Legacy format (comma after year)
            "%b %d, %Y, %I:%M %p",  # "Sep 22, 2017, 6:33 AM"
            "%B %d, %Y, %I:%M %p",  # "September 22, 2017, 6:33 AM"
            "%b %d, %Y, %I:%M:%S %p",  # With seconds
            "%B %d, %Y, %I:%M:%S %p",  # With seconds, full month
            # ISO format fallback
            "%Y-%m-%d %H:%M:%S",
        ]

        for fmt in formats:
            try:
                return datetime.strptime(ts_normalized, fmt).replace(
                    tzinfo=timezone.utc
                )
            except ValueError:
                continue

        return None
