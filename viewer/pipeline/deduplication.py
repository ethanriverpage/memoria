"""Deduplication logic for message imports."""

import hashlib
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from viewer.db import get_connection
from viewer.db.enums import MessageType, Platform
from viewer.processors.types import FILE_MESSAGE_TYPES, NormalizedMessage

logger = logging.getLogger(__name__)


class DuplicateAction(str, Enum):
    """Actions to take based on deduplication result."""

    SKIP = "skip"  # Message already exists, skip it
    INSERT = "insert"  # New message, insert it
    INSERT_VERSION = "insert_version"  # iMessage edit, insert as new version


@dataclass
class DuplicateCheckResult:
    """Result of a duplicate check."""

    is_duplicate: bool
    action: DuplicateAction
    reason: str = ""
    new_id: Optional[str] = None  # For INSERT_VERSION action
    dedup_key: Optional[str] = None  # For cross-account dedup


class DeduplicationEngine:
    """
    Handles message deduplication during import.

    Deduplication strategies:
    1. Primary: Canonical ID match (exact duplicate)
    2. Cross-account: Dedup key for received group messages (only across different exports)
    3. Edit handling: iMessage edits create version records

    Uses in-memory caches for performance during batch operations.

    Cross-account deduplication only applies ACROSS different exports, not within
    a single export. This prevents false positives when the same sender sends
    multiple messages with identical content (e.g., photos) in the same minute.
    """

    def __init__(self):
        # Cache for performance during batch operations
        self._id_cache: set[str] = set()
        # Maps dedup_key -> export_id (for cross-account dedup across exports only)
        self._dedup_key_to_export: dict[str, str] = {}
        self._cache_loaded = False

    def load_cache(self) -> None:
        """Pre-load existing IDs into cache for fast lookups."""
        if self._cache_loaded:
            return

        with get_connection() as conn:
            # Load all existing message IDs
            rows = conn.execute("SELECT id FROM messages").fetchall()
            self._id_cache = {row["id"] for row in rows}

            # Load existing dedup keys WITH their export_id
            # This allows cross-account dedup to only match across different exports
            rows = conn.execute(
                "SELECT dedup_key, export_id FROM messages WHERE dedup_key IS NOT NULL"
            ).fetchall()
            self._dedup_key_to_export = {
                row["dedup_key"]: row["export_id"] for row in rows
            }

        self._cache_loaded = True
        logger.info(
            f"Loaded dedup cache: {len(self._id_cache)} IDs, "
            f"{len(self._dedup_key_to_export)} dedup keys"
        )

    def clear_cache(self) -> None:
        """Clear the deduplication cache."""
        self._id_cache.clear()
        self._dedup_key_to_export.clear()
        self._cache_loaded = False

    def check_duplicate(
        self,
        message: NormalizedMessage,
        canonical_id: str,
        is_group: bool = False,
        export_id: Optional[str] = None,
    ) -> DuplicateCheckResult:
        """
        Check if a message is a duplicate.

        Args:
            message: The normalized message to check
            canonical_id: Pre-generated canonical ID
            is_group: Whether this is a group chat message
            export_id: ID of the current export being processed (for cross-account dedup)

        Returns:
            DuplicateCheckResult with action to take
        """
        # Ensure cache is loaded
        self.load_cache()

        # 1. Check canonical ID (exact match)
        if canonical_id in self._id_cache:
            # Special case: iMessage edits
            if message.platform == Platform.IMESSAGE:
                edit_result = self._check_imessage_edit(message, canonical_id)
                if edit_result:
                    return edit_result

            return DuplicateCheckResult(
                is_duplicate=True,
                action=DuplicateAction.SKIP,
                reason="Canonical ID already exists",
            )

        # 2. Check cross-account deduplication for received group messages
        # Never dedupe sent messages - they represent different sender contexts
        # Never dedupe reactions - they're tied to parent messages and lack stable
        # cross-account identifiers (the dedup_key would only hash empty text since
        # reactions have no text content, causing collisions with parents/other reactions)
        # Never on Discord: message IDs are the same for everybody there, so a message
        # with another ID is another one, even if it has the same text and minute
        if is_group and not message.is_from_me and message.platform != Platform.DISCORD:
            # Skip dedup_key generation for reactions
            if message.message_type == MessageType.REACTION:
                return DuplicateCheckResult(
                    is_duplicate=False,
                    action=DuplicateAction.INSERT,
                )

            dedup_key = self._generate_dedup_key(message)

            # Only consider it a duplicate if the dedup_key exists AND came from
            # a DIFFERENT export. This prevents false positives within a single
            # export (e.g., multiple photos sent in same minute).
            if dedup_key in self._dedup_key_to_export:
                existing_export_id = self._dedup_key_to_export[dedup_key]
                if existing_export_id != export_id:
                    return DuplicateCheckResult(
                        is_duplicate=True,
                        action=DuplicateAction.SKIP,
                        reason="Cross-account duplicate (same message from another account)",
                    )
                # Same export - not a cross-account duplicate, but still store
                # the dedup_key for future cross-export matching

            # Not a duplicate - include dedup key for storage
            return DuplicateCheckResult(
                is_duplicate=False,
                action=DuplicateAction.INSERT,
                dedup_key=dedup_key,
            )

        # 3. Not a duplicate
        return DuplicateCheckResult(
            is_duplicate=False,
            action=DuplicateAction.INSERT,
        )

    @staticmethod
    def can_cross_accounts(message: NormalizedMessage, is_from_me: bool) -> bool:
        """Whether other accounts of the owner can have the same group message."""
        # See check_duplicate() for why not sent messages and reactions
        return not is_from_me and message.message_type != MessageType.REACTION

    def key(self, message: NormalizedMessage) -> str:
        """Return the key that finds a group message in exports of other accounts."""
        return self._generate_dedup_key(message)

    def register_inserted(
        self,
        canonical_id: str,
        dedup_key: Optional[str] = None,
        export_id: Optional[str] = None,
    ) -> None:
        """
        Register a newly inserted message in the cache.

        Call this after successfully inserting a message.
        """
        self._id_cache.add(canonical_id)
        if dedup_key:
            self._dedup_key_to_export[dedup_key] = export_id

    def forget(self, canonical_id: str, dedup_key: Optional[str] = None) -> None:
        """Undo register_inserted() for a message that was not written after all."""
        self._id_cache.discard(canonical_id)
        if dedup_key:
            self._dedup_key_to_export.pop(dedup_key, None)

    def _check_imessage_edit(
        self,
        message: NormalizedMessage,
        base_id: str,
    ) -> Optional[DuplicateCheckResult]:
        """
        Check if this is an iMessage edit that should create a new version.

        iMessage edits have:
        - Same guid as original
        - edit_version > 0 in raw_metadata
        """
        # Check if this appears to be an edit
        edit_version = message.raw_metadata.get("edit_version")
        if not edit_version:
            return None

        # The ID already names this version, so this exact edit is in the archive
        if base_id.endswith(f":v{edit_version}"):
            return None

        # Find the next available version number
        version = 2
        while f"{base_id}:v{version}" in self._id_cache:
            version += 1

        new_id = f"{base_id}:v{version}"

        return DuplicateCheckResult(
            is_duplicate=False,
            action=DuplicateAction.INSERT_VERSION,
            new_id=new_id,
            reason=f"iMessage edit (version {version})",
        )

    def _generate_dedup_key(self, message: NormalizedMessage) -> str:
        """
        Generate dedup key for cross-account group message deduplication.

        Key components:
        - Platform
        - Timestamp (precision varies by platform and message type)
        - Sender identifier
        - Content hash (includes attachment filenames for media messages)

        NOTE: Does NOT include conversation_id because the same group chat
        will have different conversation IDs in different account exports.
        This allows detecting the same message received by multiple accounts.

        Timestamp precision by platform:
        - iMessage: Microsecond precision (source has nanosecond precision, avoids
          collisions from identical content like U+FFFC inline attachments or
          empty system messages)
        - Google Chat: Second precision (source has second-level timestamps, avoids
          collisions from identical rapid messages like "lol", "ok")
        - Other platforms (media without text): Microsecond if available, else second
        - Other platforms (text): Minute precision for cross-account matching

        This prevents false positive deduplication of multiple distinct media
        messages sent in the same minute, while still correctly matching the
        same message across different account exports.

        The tradeoff is that if Alice sends identical text messages to two different
        group chats at the exact same minute, only one would be kept. This is
        an acceptable edge case given the rarity of the scenario.
        """
        # For media messages without text, use microsecond precision when available
        # to avoid collisions between multiple photos/videos sent in the same minute.
        is_media_without_text = (
            message.message_type in FILE_MESSAGE_TYPES
            and not message.text
        )

        # iMessage has nanosecond precision timestamps - use microsecond precision
        # to avoid collisions from identical content (U+FFFC inline attachments,
        # empty system messages with same sender in same second)
        if message.platform == Platform.IMESSAGE:
            ts_str = message.timestamp.strftime("%Y%m%d%H%M%S%f")
        elif message.platform == Platform.GOOGLE_CHAT:
            # Use second precision - Google Chat has second-level timestamps
            # This prevents collisions when same sender sends identical content
            # (e.g., "lol", "ok") within the same minute
            ts_str = message.timestamp.strftime("%Y%m%d%H%M%S")
        elif is_media_without_text:
            # Check for microsecond timestamp (Snapchat provides this)
            timestamp_micros = message.raw_metadata.get("timestamp_micros")
            if timestamp_micros:
                ts_str = str(timestamp_micros)
            else:
                # Fall back to second precision for platforms without microseconds
                # (better than minute precision, but still not ideal)
                ts_str = message.timestamp.strftime("%Y%m%d%H%M%S")
        else:
            # For text messages, use minute precision for cross-account matching
            ts_minute = message.timestamp.replace(second=0, microsecond=0)
            ts_str = ts_minute.strftime("%Y%m%d%H%M")

        # Content hash - for media messages, include attachment filenames
        # to differentiate multiple photos/videos sent in the same timeframe.
        # Attachment filenames are consistent across exports of the same message.
        if is_media_without_text and message.attachments:
            # Sort filenames for consistent hashing across exports
            attachment_names = sorted(
                a.original_filename or "" for a in message.attachments
            )
            content = ":".join(attachment_names)
        else:
            content = message.text or ""
        content_hash = hashlib.sha256(content.encode()).hexdigest()[:12]

        # Combine components (no conversation_id for cross-account dedup)
        key_parts = [
            message.platform.value,
            ts_str,
            message.sender_identifier or "system",
            content_hash,
        ]

        return ":".join(key_parts)


# Singleton instance
_dedup_engine: Optional[DeduplicationEngine] = None


def get_dedup_engine() -> DeduplicationEngine:
    """Get global deduplication engine."""
    global _dedup_engine
    if _dedup_engine is None:
        _dedup_engine = DeduplicationEngine()
    return _dedup_engine
