"""Snapchat processor for data exports."""

import json
import logging
import os
import re
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional, Union

from common.preprocess import snapchat_zips
from viewer.db import get_db_path
from viewer.db.enums import Platform, MessageType, SystemAction
from viewer.private import make_private_folder
from .base import BaseProcessor
from .types import (
    NormalizedMessage,
    NormalizedConversation,
    MeIdentity,
    AttachmentRef,
    MISSING_TIMESTAMP,
)

logger = logging.getLogger(__name__)

# Tolerance in seconds for timestamp-based UUID media matching
UUID_MEDIA_TIMESTAMP_TOLERANCE = 2

# Media type mapping from Snapchat to our types
# Note: IMAGE and VIDEO are used in snap_history.json
MEDIA_TYPE_MAP = {
    "TEXT": MessageType.TEXT,
    "MEDIA": MessageType.MEDIA,
    "PHOTO": MessageType.MEDIA,
    "VIDEO": MessageType.MEDIA,
    "IMAGE": MessageType.MEDIA,  # Used in snap_history.json
    "STICKER": MessageType.STICKER,
    "SHARE": MessageType.SHARE,
    "NOTE": MessageType.AUDIO,  # Voice note
    "LOCATION": MessageType.SHARE,
}

# Group chats are keyed by UUID, direct chats by the other person's username
GROUP_KEY = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)

# Shortest media ID worth matching by its beginning alone
MIN_PARTIAL_MEDIA_ID = 12


def unpacked_exports_folder() -> Path:
    """Return the folder with the files of imported zips, next to the database."""
    return Path(get_db_path()).absolute().parent / "memoria-unpacked-exports"


def unpack_zips(path: Path, unpack: Callable[[Path, Path], None], kind: str = "") -> Path:
    """
    Unpack the zips of an export, unless that was done before.
    
    The site keeps showing the files after the import, so they have to stay.
    
    Args:
        path: Folder with the zips.
        unpack: Gets that folder, and the one to unpack to.
        kind: Tells apart what was unpacked from the same zips.
    
    Returns:
        The folder with the files
    """
    folder = unpacked_exports_folder()
    target = folder / f"{path.name}-{kind}{snapchat_zips.signature(path)}"
    if target.is_dir():
        return target
    
    make_private_folder(folder)
    # Only a complete one gets the final name
    unfinished = folder / f".{target.name}"
    shutil.rmtree(unfinished, ignore_errors=True)
    try:
        unpack(path, unfinished)
        unfinished.rename(target)
    finally:
        shutil.rmtree(unfinished, ignore_errors=True)
    return target


class SnapchatProcessor(BaseProcessor):
    """
    Processor for Snapchat data exports.
    
    Structure:
    snapchat-username-YYYYMMDD/
    └── messages/
        ├── json/
        │   ├── chat_history.json    # Chat messages with text/media
        │   └── snap_history.json    # Snap sends/receives (no content)
        └── chat_media/
            └── {media files}
    
    The json/ and chat_media/ folders may also be at the top level. Or the folder has
    the zips from Snapchat, which are unpacked into the data folder during the import.
    """
    
    @property
    def platform_name(self) -> str:
        return "Snapchat"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect Snapchat export."""
        if self._find_messages_dir(path) or snapchat_zips.has_messages(path):
            return True, 1.0
        return False, 0.0
    
    def _find_messages_dir(self, path: Path) -> Optional[Path]:
        """Find the folder holding json/ and chat_media/, if this is an export."""
        for messages_dir in (path / "messages", path):
            for filename in ("chat_history.json", "snap_history.json"):
                if (messages_dir / "json" / filename).exists():
                    return messages_dir
        return None
    
    def _load_history(self, path: Path, filename: str) -> dict[str, list[dict]]:
        """Load one history file as conversation key -> messages, or {} if unusable."""
        messages_dir = self._find_messages_dir(path)
        try:
            if messages_dir is None:
                content = snapchat_zips.read_history(path, filename)
                if content is None:
                    return {}
            else:
                history_path = messages_dir / "json" / filename
                if not history_path.exists():
                    return {}
                content = history_path.read_bytes()
            data = json.loads(content.decode('utf-8'))
        except Exception as e:
            logger.error(f"Failed to parse {filename}: {e}")
            return {}
        
        if not isinstance(data, dict):
            logger.error(f"Unexpected structure in {filename}")
            return {}
        return {key: messages for key, messages in data.items() if isinstance(messages, list)}
    
    def estimate_count(self, path: Path) -> int:
        """Estimate message count from both chat_history and snap_history."""
        return sum(
            len(messages)
            for filename in ("chat_history.json", "snap_history.json")
            for messages in self._load_history(path, filename).values()
        )
    
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Get "me" identity from messages where IsSender=true."""
        for filename in ("chat_history.json", "snap_history.json"):
            for messages in self._load_history(path, filename).values():
                for msg in messages:
                    if msg.get("IsSender") and msg.get("From"):
                        return MeIdentity(
                            platform=Platform.SNAPCHAT,
                            identifier=self._normalize_username(msg["From"]),
                        )
        return None
    
    def extract(
        self, 
        path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract from Snapchat export."""
        if not self._find_messages_dir(path) and snapchat_zips.has_messages(path):
            path = unpack_zips(path, snapchat_zips.unpack_messages)
        messages_dir = self._find_messages_dir(path)
        if messages_dir is None:
            logger.error(f"No chat_history.json or snap_history.json found in {path}")
            return
        
        media_dir = messages_dir / "chat_media"
        media_index = self._build_media_index(media_dir)
        # Timestamp-based index for UUID media files (fallback matching)
        uuid_media_by_ts = self._build_uuid_media_index(media_dir)
        
        me_identity = self.get_me_identity(path)
        me_username = me_identity.identifier if me_identity else None
        
        chats = self._load_history(path, "chat_history.json")
        snaps = self._load_history(path, "snap_history.json")
        
        # The same conversation can be in both files, each with part of its people
        for conv_key in dict.fromkeys([*chats, *snaps]):
            chat_messages = chats.get(conv_key, [])
            snap_messages = snaps.get(conv_key, [])
            if not chat_messages and not snap_messages:
                continue
            
            yield self._build_conversation(
                conv_key, chat_messages + snap_messages, me_username
            )
            
            for msg in chat_messages:
                try:
                    parsed = self._parse_message(
                        msg, conv_key, media_index, uuid_media_by_ts, me_username
                    )
                    if parsed:
                        yield parsed
                except Exception as e:
                    logger.warning(f"Failed to parse Snapchat chat message: {e}")
            
            for msg in snap_messages:
                try:
                    parsed = self._parse_snap_message(msg, conv_key, me_username)
                    if parsed:
                        yield parsed
                except Exception as e:
                    logger.warning(f"Failed to parse Snapchat snap message: {e}")
    
    def _build_conversation(
        self,
        conv_key: str,
        messages: list[dict],
        me_username: Optional[str],
    ) -> NormalizedConversation:
        """Describe a conversation from its key and all of its messages."""
        title = next(
            (
                msg["Conversation Title"].strip()
                for msg in messages
                if (msg.get("Conversation Title") or "").strip()
            ),
            None,
        )
        
        participants = {
            self._normalize_username(msg["From"]) for msg in messages if msg.get("From")
        }
        
        # A group need not have a title, so also go by its key and its senders
        others = participants - {me_username}
        is_group = bool(title or GROUP_KEY.fullmatch(conv_key) or len(others) > 1)
        
        # For DMs, the conversation key IS the other person's username
        # Add it as a participant even if they have no messages in the export
        # (e.g., deleted account, unsaved messages)
        if not is_group:
            participants.add(self._normalize_username(conv_key))
        
        return NormalizedConversation(
            platform=Platform.SNAPCHAT,
            platform_id=conv_key,
            name=title if is_group else None,
            is_group=is_group,
            participant_identifiers=sorted(participants),
        )
    
    def _build_media_index(self, media_dir: Path) -> dict[str, Path]:
        """
        Build index of media files by ID.
        
        File naming patterns:
        - YYYY-MM-DD_b~{ID}.ext - Standard media ID format
        - YYYY-MM-DD_media~zip-{UUID}.ext - ZIP-extracted media
        - YYYY-MM-DD_overlay~zip-{UUID}.png - Overlay images
        - YYYY-MM-DD_thumbnail~zip-{UUID}.jpg - Thumbnails
        - YYYY-MM-DD_media~Snapchat-{number}.zip.nomedia.ext - Older format
        """
        index = {}
        
        if not media_dir.exists():
            return index
        
        for file_path in media_dir.rglob("*"):
            if not file_path.is_file():
                continue
            
            name = file_path.name
            
            # Extract media ID from filename
            if "_b~" in name:
                # Standard media ID format: YYYY-MM-DD_b~{ID}.ext
                try:
                    parts = name.split("_b~")
                    if len(parts) >= 2:
                        media_id = "b~" + parts[1].rsplit(".", 1)[0]
                        index[media_id] = file_path
                except Exception:
                    pass
            elif "~Snapchat-" in name:
                # Older format: YYYY-MM-DD_media~Snapchat-{number}.zip.nomedia.ext
                # or: YYYY-MM-DD_overlay~Snapchat-{number}.zip.nomedia.ext
                try:
                    underscore_idx = name.find("_")
                    if underscore_idx > 0:
                        # Get everything after the date prefix
                        id_with_ext = name[underscore_idx + 1:]
                        # Remove all extensions (.zip.nomedia.mp4 -> media~Snapchat-{number})
                        # Find first dot after "Snapchat-"
                        snapchat_idx = id_with_ext.find("Snapchat-")
                        if snapchat_idx >= 0:
                            # Find first dot after the number
                            rest = id_with_ext[snapchat_idx:]
                            dot_idx = rest.find(".")
                            if dot_idx > 0:
                                media_id = id_with_ext[:snapchat_idx + dot_idx]
                            else:
                                media_id = id_with_ext.rsplit(".", 1)[0]
                            index[media_id] = file_path
                except Exception:
                    pass
            elif "_media~" in name or "_overlay~" in name or "_thumbnail~" in name:
                # ZIP-extracted formats: YYYY-MM-DD_media~zip-{UUID}.ext
                try:
                    underscore_idx = name.find("_")
                    if underscore_idx > 0:
                        id_with_ext = name[underscore_idx + 1:]
                        media_id = id_with_ext.rsplit(".", 1)[0]
                        index[media_id] = file_path
                except Exception:
                    pass
        
        return index
    
    def _build_uuid_media_index(self, media_dir: Path) -> dict[int, list[Path]]:
        """
        Build index of UUID media files by timestamp (mtime).
        
        Used for fallback matching when b~ Media ID references don't have 
        corresponding files on disk (happens when media was extracted from 
        ZIP archives with UUID-based naming).
        
        Returns:
            Dict mapping Unix timestamp (seconds) to list of media files.
        """
        index: dict[int, list[Path]] = defaultdict(list)
        
        if not media_dir.exists():
            return index
        
        for file_path in media_dir.rglob("*"):
            if not file_path.is_file():
                continue
            
            name = file_path.name
            
            # Only index UUID-style media files (not b~ files or overlays/thumbnails)
            if "_media~zip-" in name:
                try:
                    mtime = int(os.path.getmtime(file_path))
                    index[mtime].append(file_path)
                except OSError:
                    pass
        
        return dict(index)
    
    def _parse_message(
        self,
        msg: dict,
        conversation_id: str,
        media_index: dict[str, Path],
        uuid_media_by_ts: dict[int, list[Path]],
        me_username: Optional[str],
    ) -> Optional[NormalizedMessage]:
        """Parse a single Snapchat message."""
        sender = msg.get("From", "")
        if not sender:
            return None
        
        sender_normalized = self._normalize_username(sender)
        is_from_me = bool(me_username and sender_normalized == me_username)
        
        # Can also use IsSender field if available
        if msg.get("IsSender") is not None:
            is_from_me = bool(msg["IsSender"])
        
        # Parse timestamp
        timestamp_micros = msg.get("Created(microseconds)") or 0
        timestamp = self._parse_timestamp(msg.get("Created"), timestamp_micros)
        
        # Determine message type
        media_type = msg.get("Media Type") or "TEXT"
        msg_type, system_action = self._determine_message_type(media_type)
        
        # Get content
        content = msg.get("Content")
        # Content can be empty string for media-only messages, or null for system messages
        text = content if content else None
        
        # Get attachments (with timestamp fallback for UUID media)
        attachments = self._get_attachments(msg, media_index, uuid_media_by_ts, timestamp)
        
        # Build raw metadata
        raw_metadata = {
            "timestamp_micros": timestamp_micros,
            "media_type": media_type,
        }
        
        # Mark media messages without content or attachments as unavailable
        # This happens when Snapchat exports reference media files that don't exist
        # (expired snaps, not saved to Memories, etc.)
        # Frontend renders a styled placeholder similar to Instagram's deleted_share
        if not text and not attachments and msg_type in (MessageType.MEDIA, MessageType.AUDIO):
            raw_metadata["media_unavailable"] = True
        
        if msg.get("IsSaved"):
            raw_metadata["is_saved"] = True
        
        return NormalizedMessage(
            platform=Platform.SNAPCHAT,
            platform_id=None,  # Snapchat doesn't have native message IDs
            conversation_id=conversation_id,
            sender_identifier=sender_normalized,
            timestamp=timestamp,
            message_type=msg_type,
            text=text,
            is_from_me=is_from_me,
            attachments=attachments,
            system_action=system_action,
            raw_metadata=raw_metadata,
        )
    
    def _parse_snap_message(
        self,
        msg: dict,
        conversation_id: str,
        me_username: Optional[str],
    ) -> Optional[NormalizedMessage]:
        """
        Parse a single Snapchat snap_history message.
        
        Snap history entries don't have Content, Media IDs, or IsSaved fields.
        Marks these as media_unavailable for frontend to render a styled placeholder.
        """
        sender = msg.get("From", "")
        if not sender:
            return None
        
        sender_normalized = self._normalize_username(sender)
        is_from_me = bool(me_username and sender_normalized == me_username)
        
        # Use IsSender field if available (more reliable)
        if msg.get("IsSender") is not None:
            is_from_me = bool(msg["IsSender"])
        
        # Parse timestamp
        timestamp_micros = msg.get("Created(microseconds)") or 0
        timestamp = self._parse_timestamp(msg.get("Created"), timestamp_micros)
        
        # Determine message type from Media Type (IMAGE or VIDEO)
        media_type = msg.get("Media Type") or "IMAGE"
        msg_type = MEDIA_TYPE_MAP.get(media_type, MessageType.MEDIA)
        
        # Build raw metadata
        # Snaps from snap_history have no media files - mark as unavailable
        # Frontend renders a styled placeholder similar to Instagram's deleted_share
        raw_metadata = {
            "timestamp_micros": timestamp_micros,
            "media_type": media_type,
            "is_snap_history": True,  # Mark as coming from snap_history
            "media_unavailable": True,  # Snaps from history have no Media IDs
        }
        
        return NormalizedMessage(
            platform=Platform.SNAPCHAT,
            platform_id=None,  # Snapchat doesn't have native message IDs
            conversation_id=conversation_id,
            sender_identifier=sender_normalized,
            timestamp=timestamp,
            message_type=msg_type,
            text=None,  # No text - frontend shows unavailable placeholder
            is_from_me=is_from_me,
            attachments=[],  # Snaps from snap_history have no Media IDs
            system_action=None,
            raw_metadata=raw_metadata,
        )
    
    def _determine_message_type(
        self, 
        media_type: str
    ) -> tuple[MessageType, Optional[SystemAction]]:
        """Determine message type and system action from media type."""
        # System messages start with STATUS
        if media_type.startswith("STATUS"):
            system_action = self._parse_system_action(media_type)
            return MessageType.SYSTEM, system_action
        
        # Map to standard type
        msg_type = MEDIA_TYPE_MAP.get(media_type, MessageType.UNKNOWN)
        return msg_type, None
    
    def _parse_system_action(self, media_type: str) -> SystemAction:
        """Parse system action from media type."""
        media_type_upper = media_type.upper()
        
        if "ERASEDMESSAGE" in media_type_upper:
            return SystemAction.MESSAGE_DELETED
        if "PARTICIPANTREMOVED" in media_type_upper:
            return SystemAction.PARTICIPANT_REMOVED
        if "PARTICIPANTLEFT" in media_type_upper:
            return SystemAction.PARTICIPANT_LEFT
        if "PARTICIPANTADDED" in media_type_upper:
            return SystemAction.PARTICIPANT_ADDED
        if "SAVETOCAMERAROLL" in media_type_upper:
            return SystemAction.OTHER
        
        return SystemAction.OTHER
    
    def _get_attachments(
        self, 
        msg: dict, 
        media_index: dict[str, Path],
        uuid_media_by_ts: dict[int, list[Path]],
        timestamp: datetime,
    ) -> list[AttachmentRef]:
        """
        Get attachments for a message.
        
        Uses two strategies:
        1. Direct lookup by Media ID (for b~ format files)
        2. Timestamp-based fallback for UUID media files when b~ file is missing
        
        The fallback is needed because Snapchat exports sometimes extract media
        from ZIP archives with UUID-based names, while the JSON still references
        the original b~ Media ID that no longer exists on disk.
        """
        attachments = []
        
        media_ids_str = msg.get("Media IDs", "")
        if not media_ids_str:
            return attachments
        
        # Multiple media IDs are separated by " | " (space-pipe-space)
        media_ids = [mid.strip() for mid in media_ids_str.split(" | ") if mid.strip()]
        
        for media_id in media_ids:
            # Strategy 1: Direct lookup by Media ID
            if media_id in media_index:
                file_path = media_index[media_id]
                attachments.append(AttachmentRef(
                    source_path=file_path,
                    original_filename=file_path.name,
                    mime_type=self._guess_mime_type(file_path),
                ))
                continue
            
            # Strategy 2: Try partial match - sometimes IDs are truncated
            # Only if one file fits, so as not to show someone else's photo
            partial_matches = [
                file_path
                for indexed_id, file_path in media_index.items()
                if min(len(media_id), len(indexed_id)) >= MIN_PARTIAL_MEDIA_ID
                and (indexed_id.startswith(media_id) or media_id.startswith(indexed_id))
            ]
            
            if len(partial_matches) == 1:
                partial_match = partial_matches[0]
                attachments.append(AttachmentRef(
                    source_path=partial_match,
                    original_filename=partial_match.name,
                    mime_type=self._guess_mime_type(partial_match),
                ))
                continue
            
            # Strategy 3: Timestamp-based fallback for UUID media files
            # Only use this for b~ format IDs that had no direct match
            if media_id.startswith("b~"):
                matched_file = self._match_uuid_media_by_timestamp(
                    timestamp, uuid_media_by_ts
                )
                if matched_file:
                    attachments.append(AttachmentRef(
                        source_path=matched_file,
                        original_filename=matched_file.name,
                        mime_type=self._guess_mime_type(matched_file),
                    ))
        
        return attachments
    
    def _match_uuid_media_by_timestamp(
        self,
        timestamp: datetime,
        uuid_media_by_ts: dict[int, list[Path]],
    ) -> Optional[Path]:
        """
        Match a message to a UUID media file by timestamp.
        
        Looks for UUID media files within a small tolerance window around
        the message timestamp. Only returns a match if exactly one candidate
        is found (to avoid ambiguous matches).
        
        Files are removed from the index once matched to prevent double-matching.
        """
        ts_sec = int(timestamp.timestamp())
        
        # Collect candidates within tolerance window
        candidates: list[tuple[int, Path]] = []
        for check_ts in range(
            ts_sec - UUID_MEDIA_TIMESTAMP_TOLERANCE,
            ts_sec + UUID_MEDIA_TIMESTAMP_TOLERANCE + 1
        ):
            if check_ts in uuid_media_by_ts:
                for file_path in uuid_media_by_ts[check_ts]:
                    candidates.append((check_ts, file_path))
        
        # Only match if exactly one candidate (avoid ambiguous matches)
        if len(candidates) == 1:
            ts_key, file_path = candidates[0]
            # Remove from index to prevent double-matching
            uuid_media_by_ts[ts_key].remove(file_path)
            if not uuid_media_by_ts[ts_key]:
                del uuid_media_by_ts[ts_key]
            return file_path
        
        return None
    
    def _parse_timestamp(self, ts_str: Optional[str], epoch: int = 0) -> datetime:
        """
        Parse Snapchat timestamp.
        
        Args:
            ts_str: Date as text
            epoch: "Created(microseconds)", used if the text is unusable.
                Despite its name it holds milliseconds in many exports.
        """
        ts_str = ts_str or ""
        
        # Primary format: "2024-04-20 01:29:22 UTC"
        try:
            return datetime.strptime(
                ts_str, 
                "%Y-%m-%d %H:%M:%S UTC"
            ).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        
        # Try without UTC suffix
        try:
            return datetime.strptime(
                ts_str, 
                "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        
        if epoch:
            # Microseconds since 1970 have 16 digits, milliseconds have 13
            divisor = 1_000_000 if epoch >= 10**14 else 1_000
            return datetime.fromtimestamp(epoch / divisor, tz=timezone.utc)
        
        logger.warning(f"Failed to parse timestamp: {ts_str!r}")
        return MISSING_TIMESTAMP

