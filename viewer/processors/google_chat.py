"""Google Chat processor for Google Takeout exports."""

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional, Union

from common.detection import find_google_path
from viewer.db.enums import Platform, MessageType, SystemAction
from .base import BaseProcessor
from .types import (
    NormalizedMessage,
    NormalizedConversation,
    MeIdentity,
    AttachmentRef,
    MISSING_TIMESTAMP,
)

logger = logging.getLogger(__name__)

# Takeout only shortens long filenames, so a shorter name is not a cut-off one
MIN_TRUNCATED_STEM = 30


class GoogleChatProcessor(BaseProcessor):
    """
    Processor for Google Chat exports from Google Takeout.
    
    Structure, which may also be inside a Takeout/ folder:
    Google Chat/
    ├── Groups/
    │   ├── DM XXXXXXXXXXXXX/
    │   │   ├── messages.json
    │   │   ├── group_info.json
    │   │   └── {media files}
    │   └── Space XXXXXXXXX/
    │       ├── messages.json
    │       ├── group_info.json
    │       └── {media files}
    └── Users/
        └── User XXXXXXXXXXXXX/
            └── user_info.json
    """
    
    @property
    def platform_name(self) -> str:
        return "Google Chat"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect Google Chat export."""
        google_chat_path = find_google_path(path, "Google Chat", "Groups")
        if google_chat_path.exists() and google_chat_path.is_dir():
            return True, 1.0
        return False, 0.0
    
    def estimate_count(self, path: Path) -> int:
        """Estimate message count."""
        count = 0
        groups_path = find_google_path(path, "Google Chat", "Groups")
        
        if not groups_path.exists():
            return 0
        
        for conv_dir in groups_path.iterdir():
            if not conv_dir.is_dir():
                continue
            
            messages_file = conv_dir / "messages.json"
            if messages_file.exists():
                try:
                    data = json.loads(messages_file.read_text(encoding='utf-8'))
                    count += len(data.get("messages", []))
                except Exception:
                    pass
        
        return count
    
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Get owner identity from user_info.json."""
        users_path = find_google_path(path, "Google Chat", "Users")
        
        if not users_path.exists():
            return None
        
        for user_dir in users_path.iterdir():
            if not user_dir.is_dir():
                continue
            
            user_info = user_dir / "user_info.json"
            if user_info.exists():
                try:
                    data = json.loads(user_info.read_text(encoding='utf-8'))
                    if "user" in data:
                        email = data["user"].get("email", "")
                        name = data["user"].get("name")
                        if email:
                            return MeIdentity(
                                platform=Platform.GOOGLE_CHAT,
                                identifier=email.lower(),
                                display_name=name,
                            )
                except Exception as e:
                    logger.warning(f"Failed to parse user_info.json: {e}")
        
        return None
    
    def extract(
        self, 
        path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract from Google Chat export."""
        me_identity = self.get_me_identity(path)
        me_email = me_identity.identifier.lower() if me_identity else None
        
        groups_path = find_google_path(path, "Google Chat", "Groups")
        
        if not groups_path.exists():
            logger.error(f"No Google Chat/Groups found in {path}")
            return
        
        for conv_dir in sorted(groups_path.iterdir()):
            if not conv_dir.is_dir():
                continue
            
            conv_name = conv_dir.name
            is_group = conv_name.startswith("Space ")
            platform_id = conv_name
            
            # Check if conversation has messages before importing
            messages_file = conv_dir / "messages.json"
            if not messages_file.exists():
                logger.debug(f"Skipping {conv_name}: no messages.json")
                continue
            
            try:
                messages_data = json.loads(messages_file.read_text(encoding='utf-8'))
                message_list = messages_data.get("messages", [])
                if not message_list:
                    logger.debug(f"Skipping {conv_name}: empty messages array")
                    continue
            except Exception as e:
                logger.warning(f"Failed to read messages.json for {conv_name}: {e}")
                continue
            
            # Get group name and members from group_info.json
            group_name = None
            participants = []
            display_names = {}
            group_info = conv_dir / "group_info.json"
            if group_info.exists():
                try:
                    data = json.loads(group_info.read_text(encoding='utf-8'))
                    group_name = data.get("name")  # Only present for Spaces
                    members = data.get("members", [])
                    for m in members:
                        email = m.get("email", "").lower()
                        if email:
                            participants.append(email)
                            name = m.get("name")
                            if name:
                                display_names[email] = name
                except Exception as e:
                    logger.warning(f"Failed to parse group_info.json: {e}")
            
            # A "DM" can also be an unnamed chat between several people
            is_group = is_group or len(participants) > 2
            
            # Yield conversation (only if it has messages)
            yield NormalizedConversation(
                platform=Platform.GOOGLE_CHAT,
                platform_id=platform_id,
                name=group_name if is_group else None,
                is_group=is_group,
                participant_identifiers=participants,
                participant_display_names=display_names,
            )
            
            # Yield messages
            yield from self._extract_messages_from_data(
                message_list,
                conv_dir, 
                platform_id, 
                me_email
            )
    
    def _extract_messages_from_data(
        self,
        messages: list[dict],
        conv_dir: Path,
        conversation_id: str,
        me_email: Optional[str],
    ) -> Iterator[NormalizedMessage]:
        """Extract messages from pre-loaded messages list."""
        # Track used files to handle Google's (N) suffix deduplication
        used_files: set[str] = set()
        
        for msg in messages:
            try:
                parsed = self._parse_message(msg, conv_dir, conversation_id, me_email, used_files)
                if parsed:
                    yield parsed
            except Exception as e:
                logger.warning(f"Failed to parse message: {e}")
    
    def _parse_message(
        self,
        msg: dict,
        conv_dir: Path,
        conversation_id: str,
        me_email: Optional[str],
        used_files: Optional[set] = None,
    ) -> Optional[NormalizedMessage]:
        """Parse a single message."""
        creator = msg.get("creator") or {}
        sender_email = creator.get("email") or ""
        sender_name = creator.get("name") or ""
        
        # Apps and deleted accounts have no email, but may have a name
        sender_email_lower = (sender_email or sender_name).lower() or None
        
        # Determine if from me
        is_from_me = bool(me_email and sender_email.lower() == me_email)
        
        # Parse timestamp
        timestamp = self._parse_timestamp(msg.get("created_date", ""))
        
        # Determine message type
        msg_type = self._determine_message_type(msg)
        system_action = (
            SystemAction.MESSAGE_DELETED if msg_type == MessageType.SYSTEM else None
        )
        
        # Get attachments
        attachments = self._get_attachments(msg, conv_dir, used_files)
        
        # Build raw metadata
        raw_metadata = {
            "sender_display_name": sender_name,
        }
        
        # Add user type if not human
        user_type = creator.get("user_type")
        if user_type and user_type != "Human":
            raw_metadata["user_type"] = user_type
        
        # Add annotations metadata if present
        annotations = msg.get("annotations")
        if annotations:
            raw_metadata["annotations"] = annotations
        
        # Add topic ID
        topic_id = msg.get("topic_id")
        if topic_id:
            raw_metadata["topic_id"] = topic_id
        
        message_id = msg.get("message_id")
        if not message_id:
            # Without an ID of its own, the message is identified by its content
            content = json.dumps(msg, sort_keys=True).encode()
            message_id = f"{conversation_id}/{hashlib.sha256(content).hexdigest()[:24]}"
        
        return NormalizedMessage(
            platform=Platform.GOOGLE_CHAT,
            platform_id=message_id,
            conversation_id=conversation_id,
            sender_identifier=sender_email_lower,
            timestamp=timestamp,
            message_type=msg_type,
            text=msg.get("text"),
            is_from_me=is_from_me,
            attachments=attachments,
            system_action=system_action,
            raw_metadata=raw_metadata,
        )
    
    def _determine_message_type(self, msg: dict) -> MessageType:
        """Determine message type from message data."""
        # Check for attachments first
        if msg.get("attached_files"):
            return MessageType.MEDIA
        
        if msg.get("message_state") == "DELETED" and not msg.get("text"):
            return MessageType.SYSTEM
        
        # Check annotations for share types
        annotations = msg.get("annotations", [])
        if annotations:
            for ann in annotations:
                if any(key in ann for key in ["youtube_metadata", "url_metadata", "drive_metadata"]):
                    return MessageType.SHARE
        
        return MessageType.TEXT
    
    def _get_attachments(
        self, 
        msg: dict, 
        conv_dir: Path,
        used_files: Optional[set] = None
    ) -> list[AttachmentRef]:
        """Get attachments for a message.
        
        Always creates an AttachmentRef for each attached_file entry, even if the
        file doesn't exist on disk. This ensures "File not available" is shown
        for missing files rather than empty messages.
        """
        if used_files is None:
            used_files = set()
            
        attachments = []
        
        for att in msg.get("attached_files", []):
            export_name = att.get("export_name", "")
            original_name = att.get("original_name", export_name)
            
            if not export_name:
                continue
            
            # Handle filename conversion: special chars in JSON become _ on disk
            # - ? for account_id parameters (?account_id= -> _account_id=)
            # - ' for apostrophes (Ryan's -> Ryan_s)
            disk_filename = export_name.replace("?", "_").replace("'", "_")
            source_path = conv_dir / disk_filename
            
            # Google Takeout adds (N) suffixes for duplicate filenames, but the JSON
            # export_name doesn't include these. Try to find the actual file.
            if not source_path.exists() or str(source_path) in used_files:
                found_path = self._find_matching_file(conv_dir, disk_filename, used_files)
                if not found_path:
                    # Fallback: try to find truncated filename
                    found_path = self._find_truncated_file(conv_dir, disk_filename, used_files)
                if found_path:
                    source_path = found_path
                # If not found, source_path remains the expected path (for "File not available")
            
            # Mark found files as used so we don't match them again
            if source_path.exists():
                used_files.add(str(source_path))
            
            # Always create AttachmentRef - if file doesn't exist, it will show as missing
            attachments.append(AttachmentRef(
                source_path=source_path,
                original_filename=original_name,
                mime_type=None,  # Not provided in export
            ))
        
        return attachments
    
    def _find_matching_file(
        self, 
        conv_dir: Path, 
        filename: str, 
        used_files: Optional[set] = None
    ) -> Optional[Path]:
        """
        Find a file that matches the given filename, accounting for Google's (N) suffixes.
        
        Google Takeout adds (N) suffixes when multiple files would have the same name.
        E.g., File-2017-02-14.png in JSON becomes File-2017-02-14(1).png on disk.
        
        Args:
            conv_dir: Conversation directory to search
            filename: Expected filename from JSON
            used_files: Set of already-matched files to avoid reuse
        """
        if used_files is None:
            used_files = set()
            
        # Try exact match first
        exact_path = conv_dir / filename
        if exact_path.exists() and str(exact_path) not in used_files:
            return exact_path
        
        # Parse the filename to find base and extension
        stem = Path(filename).stem
        suffix = Path(filename).suffix
        
        # Find all candidates with (N) pattern and sort by number
        candidates = []
        for candidate in conv_dir.iterdir():
            if not candidate.is_file():
                continue
            if str(candidate) in used_files:
                continue
            
            candidate_stem = candidate.stem
            candidate_suffix = candidate.suffix
            
            # Check if suffixes match
            if candidate_suffix.lower() != suffix.lower():
                continue
            
            # Check if stem matches the pattern: {stem}({number})
            if candidate_stem.startswith(stem):
                remainder = candidate_stem[len(stem):]
                # Check for (N) pattern
                if remainder.startswith('(') and remainder.endswith(')'):
                    try:
                        num = int(remainder[1:-1])
                        candidates.append((num, candidate))
                    except ValueError:
                        continue
        
        # Return the lowest-numbered unused candidate
        if candidates:
            candidates.sort(key=lambda x: x[0])
            return candidates[0][1]
        
        return None
    
    def _find_truncated_file(
        self, 
        conv_dir: Path, 
        filename: str, 
        used_files: Optional[set] = None
    ) -> Optional[Path]:
        """
        Find a file that may have been truncated by Google Takeout.
        
        Google Takeout sometimes truncates long filenames when saving to disk,
        but stores the full filename in messages.json.
        """
        if used_files is None:
            used_files = set()
            
        stem = Path(filename).stem
        suffix = Path(filename).suffix.lower()
        
        # Find candidates where the disk filename is a prefix of the expected name
        candidates = []
        for candidate in conv_dir.iterdir():
            if not candidate.is_file():
                continue
            if str(candidate) in used_files:
                continue
            if candidate.suffix.lower() != suffix:
                continue
            
            candidate_stem = candidate.stem
            # Check if expected stem starts with candidate stem (truncation)
            # and candidate is actually shorter
            if (
                stem.startswith(candidate_stem)
                and MIN_TRUNCATED_STEM <= len(candidate_stem) < len(stem)
            ):
                candidates.append(candidate)
        
        # Return the longest match (least truncated) if multiple candidates
        if candidates:
            return max(candidates, key=lambda p: len(p.stem))
        
        return None
    
    def _parse_timestamp(self, ts_str: str) -> datetime:
        """Parse Google Chat verbose timestamp format."""
        # Newer exports put a narrow no-break space before AM/PM
        ts_str = " ".join((ts_str or "").split())
        if not ts_str:
            return MISSING_TIMESTAMP
        
        # Format: "Thursday, November 3, 2016 at 11:59:50 AM UTC"
        try:
            return datetime.strptime(
                ts_str, 
                "%A, %B %d, %Y at %I:%M:%S %p UTC"
            ).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        
        # Try alternate formats
        alternate_formats = [
            "%A, %B %d, %Y at %I:%M:%S %p %Z",  # With timezone name
            "%B %d, %Y at %I:%M:%S %p UTC",     # Without day name
            "%Y-%m-%d %H:%M:%S UTC",            # ISO-like
        ]
        
        for fmt in alternate_formats:
            try:
                return datetime.strptime(ts_str, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        
        logger.warning(f"Failed to parse timestamp: {ts_str}")
        return MISSING_TIMESTAMP

