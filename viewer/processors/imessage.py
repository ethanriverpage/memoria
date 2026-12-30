"""iMessage processor for Mac and iPhone exports."""

import logging
import plistlib
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Iterator, NamedTuple, Optional, Tuple, Union

from common.files.letter_case import find_file
from common.files.sqlite import open_readonly, pending_files
from viewer.db.enums import Platform, MessageType, SystemAction
from .base import BaseProcessor
from .types import (
    NormalizedMessage,
    NormalizedConversation,
    MeIdentity,
    AttachmentRef,
)

logger = logging.getLogger(__name__)

# Apple Cocoa epoch: 2001-01-01 00:00:00 UTC
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

# Offset between Unix epoch and Apple epoch in seconds
APPLE_EPOCH_OFFSET = 978307200

# Reaction type codes (2000-2007 add, 3000-3007 remove)
REACTION_CODES = {
    2000: "love",
    2001: "like",
    2002: "dislike",
    2003: "laugh",
    2004: "emphasis",
    2005: "question",
    # 2006 = custom emoji (need to extract actual emoji)
    2007: "sticker",
}

# (item_type, group_action_type) to system action mapping. An item type whose
# action is not listed falls back to ITEM_TYPE_DEFAULTS.
GROUP_ACTION_MAP = {
    (1, 0): SystemAction.PARTICIPANT_ADDED,
    (1, 1): SystemAction.PARTICIPANT_REMOVED,
    (2, 0): SystemAction.NAME_CHANGED,
    (3, 0): SystemAction.PARTICIPANT_LEFT,
    (3, 1): SystemAction.PHOTO_CHANGED,
    (3, 2): SystemAction.PHOTO_CHANGED,  # Photo removed
}

ITEM_TYPE_DEFAULTS = {
    1: SystemAction.OTHER,
    2: SystemAction.NAME_CHANGED,
    3: SystemAction.OTHER,
    4: SystemAction.OTHER,  # Location sharing
    5: SystemAction.OTHER,  # Audio message kept
    6: SystemAction.OTHER,  # FaceTime / SharePlay
}

# Databases older than macOS 10.13 / iOS 11 store dates in seconds rather than
# nanoseconds. As seconds, this bound is the year 5138; as nanoseconds, it is
# 100 seconds after the Apple epoch, so the two ranges cannot be confused.
MAX_SECONDS_TIMESTAMP = 100_000_000_000


class DatabaseSummary(NamedTuple):
    """What a scan has to know about a database."""
    
    has_chats: bool = False
    message_count: int = 0
    has_sent_messages: bool = False


def decode_attributed_body(blob: bytes) -> Tuple[Optional[str], dict]:
    """
    Decode text from NSTypedStream-encoded NSAttributedString blob.
    
    Starting with macOS Ventura (13.0) and iOS 16, Apple stores message text
    in the attributedBody column as a serialized NSMutableAttributedString
    using NSTypedStream format (NSArchiver), rather than in the text column.
    
    Args:
        blob: Raw bytes from attributedBody column
        
    Returns:
        Tuple of (text, metadata) where:
        - text: Decoded UTF-8 string, empty string for empty messages, 
                or None if decoding failed
        - metadata: Dict with rich text attributes found in the blob
    """
    if not blob or len(blob) < 10:
        return None, {}
    
    # Verify NSTypedStream header: \x04\x0bstreamtyped
    if not blob.startswith(b'\x04\x0bstreamtyped'):
        return None, {'error': 'Invalid NSTypedStream header'}
    
    # Find the text marker \x01+ which precedes the string content
    idx = blob.find(b'\x01+')
    if idx == -1:
        return None, {'error': 'No text marker found'}
    
    length_start = idx + 2
    if length_start >= len(blob):
        return None, {'error': 'Truncated blob'}
    
    # Decode length - can be single byte or multi-byte
    first_byte = blob[length_start]
    
    if first_byte == 0:
        # Empty string (common for is_empty=1 messages)
        return '', {}
    
    if first_byte < 0x80:
        # Single byte length (1-127 characters)
        text_length = first_byte
        text_start = length_start + 1
    elif first_byte == 0x81:
        # 2-byte little-endian length
        if length_start + 3 > len(blob):
            return None, {'error': 'Truncated length'}
        text_length = int.from_bytes(blob[length_start + 1:length_start + 3], 'little')
        text_start = length_start + 3
    elif first_byte == 0x82:
        # 4-byte little-endian length
        if length_start + 5 > len(blob):
            return None, {'error': 'Truncated length'}
        text_length = int.from_bytes(blob[length_start + 1:length_start + 5], 'little')
        text_start = length_start + 5
    else:
        return None, {'error': f'Unknown length encoding: 0x{first_byte:02x}'}
    
    text_end = text_start + text_length
    if text_end > len(blob):
        return None, {'error': f'Text extends beyond blob: {text_end} > {len(blob)}'}
    
    # Decode UTF-8 text
    try:
        text = blob[text_start:text_end].decode('utf-8')
    except UnicodeDecodeError:
        # Fall back to replacement for invalid sequences
        text = blob[text_start:text_end].decode('utf-8', errors='replace')
    
    # Extract metadata about rich attributes
    metadata = {}
    if b'__kIMMentionConfirmedMention' in blob:
        metadata['has_mentions'] = True
    if b'__kIMFileTransferGUIDAttributeName' in blob:
        metadata['has_inline_attachment'] = True
    if b'__kIMCalendarEventAttributeName' in blob:
        metadata['has_calendar_event'] = True
    if b'__kIMLinkAttributeName' in blob:
        metadata['has_links'] = True
    
    # Object replacement character indicates inline attachment placeholder
    if '\ufffc' in text:
        metadata['has_object_replacement'] = True
    
    return text, metadata


def decode_payload_data(blob: bytes) -> Tuple[Optional[str], dict]:
    """
    Decode display text and metadata from NSKeyedArchiver-encoded payload_data.
    
    Used for iMessage app messages (Apple Cash, GamePigeon, Fitness sharing, etc.)
    where content is stored in payload_data rather than text/attributedBody.
    
    The payload_data column contains an NSKeyedArchiver binary plist with a
    specific structure for iMessage app content. Key fields include:
    - ldtext: The localized display text shown to users
    - caption: App caption (e.g., "Apple Cash")
    - subcaption: Secondary text (e.g., "$25.00 Payment")
    - an: App name
    
    Args:
        blob: Raw bytes from payload_data column
        
    Returns:
        Tuple of (text, metadata) where:
        - text: The ldtext display string, or None if not found/decodable
        - metadata: Dict with app_name, caption, subcaption if present
    """
    if not blob or len(blob) < 10:
        return None, {}
    
    try:
        plist = plistlib.loads(blob)
    except Exception as e:
        logger.debug(f"Failed to parse payload_data plist: {e}")
        return None, {}
    
    # NSKeyedArchiver format stores objects in $objects array
    objects = plist.get('$objects', [])
    if not objects or len(objects) < 2:
        return None, {'error': 'Invalid NSKeyedArchiver structure'}
    
    # Build a map of key names to their indices in $objects
    key_indices = {}
    for i, obj in enumerate(objects):
        if isinstance(obj, str):
            key_indices[obj] = i
    
    # The root object at $objects[1] contains NS.keys and NS.objects
    # which map key indices to value indices
    root = objects[1] if len(objects) > 1 else None
    if not isinstance(root, dict):
        return None, {'error': 'Root object is not a dictionary'}
    
    ns_keys = root.get('NS.keys', [])
    ns_objects = root.get('NS.objects', [])
    
    # Build key->value index mapping from the UID references
    key_to_value_idx = {}
    for i, key_uid in enumerate(ns_keys):
        if i < len(ns_objects):
            # Extract index from CFKeyedArchiverUID (it's a plistlib.UID object)
            key_idx = key_uid if isinstance(key_uid, int) else getattr(key_uid, 'data', None)
            value_idx = ns_objects[i] if isinstance(ns_objects[i], int) else getattr(ns_objects[i], 'data', None)
            if key_idx is not None and value_idx is not None:
                # Get the actual key string
                if key_idx < len(objects) and isinstance(objects[key_idx], str):
                    key_name = objects[key_idx]
                    key_to_value_idx[key_name] = value_idx
    
    def get_string_value(key_name: str) -> Optional[str]:
        """Get string value for a key from the archived objects."""
        value_idx = key_to_value_idx.get(key_name)
        if value_idx is None:
            return None
        
        # The value might be stored directly or in a nested structure
        if value_idx < len(objects):
            value = objects[value_idx]
            if isinstance(value, str):
                return value
            # Sometimes the value is in a nested dict with its own NS.keys/NS.objects
            if isinstance(value, dict) and 'NS.keys' in value:
                # This is a nested dictionary - try to find string values
                nested_keys = value.get('NS.keys', [])
                nested_objects = value.get('NS.objects', [])
                for j, nk in enumerate(nested_keys):
                    nk_idx = nk if isinstance(nk, int) else getattr(nk, 'data', None)
                    if nk_idx and nk_idx < len(objects) and objects[nk_idx] == key_name:
                        no_idx = nested_objects[j] if isinstance(nested_objects[j], int) else getattr(nested_objects[j], 'data', None)
                        if no_idx and no_idx < len(objects) and isinstance(objects[no_idx], str):
                            return objects[no_idx]
        return None
    
    # Also check nested userInfo dict which may contain caption/subcaption
    user_info_idx = key_to_value_idx.get('userInfo')
    user_info_values = {}
    if user_info_idx and user_info_idx < len(objects):
        user_info = objects[user_info_idx]
        if isinstance(user_info, dict) and 'NS.keys' in user_info:
            ui_keys = user_info.get('NS.keys', [])
            ui_objects = user_info.get('NS.objects', [])
            for j, uk in enumerate(ui_keys):
                uk_idx = uk if isinstance(uk, int) else getattr(uk, 'data', None)
                if uk_idx and uk_idx < len(objects) and isinstance(objects[uk_idx], str):
                    key_name = objects[uk_idx]
                    uo_idx = ui_objects[j] if isinstance(ui_objects[j], int) else getattr(ui_objects[j], 'data', None)
                    if uo_idx and uo_idx < len(objects) and isinstance(objects[uo_idx], str):
                        user_info_values[key_name] = objects[uo_idx]
    
    # Extract the key fields
    ldtext = get_string_value('ldtext')
    app_name = get_string_value('an')
    caption = user_info_values.get('caption') or get_string_value('caption')
    subcaption = user_info_values.get('subcaption') or get_string_value('subcaption')
    
    # Build metadata
    metadata = {}
    if app_name:
        metadata['app_name'] = app_name
    if caption:
        metadata['caption'] = caption
    if subcaption:
        metadata['subcaption'] = subcaption
    
    return ldtext, metadata


class IMessageProcessor(BaseProcessor):
    """
    Processor for iMessage exports.
    
    Supports:
    - Mac exports (chat.db in root)
    - iPhone exports (SMS/sms.db)
    """
    
    def __init__(self):
        # By path, with the state of the files that it is about
        self._summaries: dict[Path, tuple[tuple, DatabaseSummary]] = {}
    
    @property
    def platform_name(self) -> str:
        return "iMessage"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect iMessage export."""
        # Mac export - verify it has required tables
        chat_db = path / "chat.db"
        if chat_db.exists() and self._is_valid_imessage_db(chat_db):
            return True, 1.0
        
        # iPhone export - verify it has required tables
        sms_db = path / "SMS" / "sms.db"
        if sms_db.exists() and self._is_valid_imessage_db(sms_db):
            return True, 1.0
        
        return False, 0.0
    
    def estimate_count(self, path: Path) -> int:
        """Estimate message count."""
        db_path = self._get_db_path(path)
        if not db_path:
            return 0
        
        return self._summarize(db_path).message_count
    
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """
        Detect "me" identity from export.
        
        iMessage doesn't have explicit "me" info, but we can infer
        from is_from_me=1 messages. For iMessage, we return a generic
        identity since the actual identifiers are in the handles table.
        """
        db_path = self._get_db_path(path)
        if not db_path:
            return None
        
        if not self._summarize(db_path).has_sent_messages:
            return None
        
        # Return a placeholder - actual identity determined by is_from_me
        return MeIdentity(
            platform=Platform.IMESSAGE,
            identifier="me",  # Placeholder - iMessage uses is_from_me flag
            display_name="Me",
        )
    
    def extract(
        self, 
        path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract messages from iMessage database."""
        db_path = self._get_db_path(path)
        if not db_path:
            logger.error(f"No iMessage database found in {path}")
            return
        
        is_iphone = db_path.name == "sms.db"
        attachments_base = self._get_attachments_base(path, is_iphone)
        
        with open_readonly(db_path) as conn:
            conn.row_factory = sqlite3.Row
            
            # Check schema for available columns
            has_date_edited = self._column_exists(conn, "message", "date_edited")
            has_associated_emoji = self._column_exists(conn, "message", "associated_message_emoji")
            has_other_handle = self._column_exists(conn, "message", "other_handle")
            has_attributed_body = self._column_exists(conn, "message", "attributedBody")
            has_message_summary_info = self._column_exists(conn, "message", "message_summary_info")
            has_payload_data = self._column_exists(conn, "message", "payload_data")
            optional_columns = {
                column: self._column_exists(conn, "message", column)
                for column in ("is_audio_message", "is_empty", "group_action_type", "group_title")
            }
            
            # First yield conversations (with group photos for iPhone exports)
            yield from self._extract_conversations(conn, path, is_iphone)
            
            # Then yield messages
            yield from self._extract_messages(
                conn, 
                attachments_base, 
                is_iphone,
                has_date_edited,
                has_associated_emoji,
                has_other_handle,
                has_attributed_body,
                has_message_summary_info,
                has_payload_data,
                optional_columns,
            )
    
    def _get_db_path(self, path: Path) -> Optional[Path]:
        """Get path to chat database.
        
        Validates that the database has required tables before returning.
        Some exports have both chat.db and SMS/sms.db, but chat.db may be empty.
        """
        # Check chat.db first (Mac export), but verify it has required tables
        chat_db = path / "chat.db"
        if chat_db.exists() and self._is_valid_imessage_db(chat_db):
            return chat_db
        
        # Check SMS/sms.db (iPhone export)
        sms_db = path / "SMS" / "sms.db"
        if sms_db.exists() and self._is_valid_imessage_db(sms_db):
            return sms_db
        
        return None
    
    def _is_valid_imessage_db(self, db_path: Path) -> bool:
        """Check if an iMessage database has the required tables."""
        return self._summarize(db_path).has_chats
    
    def _summarize(self, db_path: Path) -> DatabaseSummary:
        """
        Look into a database once, however often a scan asks about it.
        
        Large databases are slow to go through, and even slower if they have to be
        copied first.
        """
        try:
            state = tuple(
                (path.name, path.stat().st_size, path.stat().st_mtime_ns)
                for path in (db_path, *pending_files(db_path))
            )
        except OSError as e:
            logger.warning(f"Could not read {db_path}: {e}")
            return DatabaseSummary()
        
        known = self._summaries.get(db_path)
        if known and known[0] == state:
            return known[1]
        
        summary = DatabaseSummary()
        try:
            with open_readonly(db_path) as conn:
                has_chats = conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'chat')"
                ).fetchone()[0]
                summary = DatabaseSummary(has_chats=bool(has_chats))
                if has_chats:
                    summary = summary._replace(
                        message_count=conn.execute(
                            "SELECT COUNT(*) FROM message"
                        ).fetchone()[0]
                    )
                    sent = conn.execute(
                        "SELECT EXISTS (SELECT 1 FROM message WHERE is_from_me = 1)"
                    ).fetchone()[0]
                    summary = summary._replace(has_sent_messages=bool(sent))
        except OSError as e:
            # Such as no space for a copy. It may work the next time
            logger.warning(f"Could not read {db_path}: {e}")
            return summary
        except sqlite3.Error as e:
            logger.debug(f"Could not summarize {db_path}: {e}")
        self._summaries[db_path] = (state, summary)
        return summary
    
    def _get_attachments_base(self, path: Path, is_iphone: bool) -> Path:
        """Get base path for attachments."""
        if is_iphone:
            return path / "SMS"
        return path
    
    def _extract_group_photo(self, export_path: Path, chat_identifier: str) -> Optional[bytes]:
        """
        Extract group photo from MessagesMetaData directory (iPhone exports only).
        
        iPhone exports store group photos at:
        MessagesMetaData/<hash1>/<hash2>/<service>;+;<chat_id>/GroupPhotoImage
        
        Where:
        - hash1, hash2 are directory hashes (2 characters each)
        - service is 'iMessage', 'SMS', or 'any'
        - chat_id is the numeric chat identifier (e.g., 'chat100000000000000001')
        
        Args:
            export_path: Root path of the iPhone export
            chat_identifier: The chat identifier (e.g., 'chat100000000000000001')
            
        Returns:
            Photo bytes if found, None otherwise
        """
        metadata_dir = export_path / "MessagesMetaData"
        if not metadata_dir.exists():
            return None
        
        # Try different service prefixes (iMessage, SMS, any)
        for service_prefix in ["iMessage;+;", "SMS;+;", "any;+;"]:
            search_name = f"{service_prefix}{chat_identifier}"
            
            # Search recursively for the GroupPhotoImage file
            # Path structure: MessagesMetaData/<hash>/<hash>/<service>;+;<chat_id>/GroupPhotoImage
            for match in metadata_dir.rglob(f"*/{search_name}/GroupPhotoImage"):
                if match.exists() and match.is_file():
                    try:
                        photo_bytes = match.read_bytes()
                        logger.debug(f"Found group photo for {chat_identifier}: {match}")
                        return photo_bytes
                    except Exception as e:
                        logger.warning(f"Failed to read group photo {match}: {e}")
        
        return None
    
    def _column_exists(self, conn: sqlite3.Connection, table: str, column: str) -> bool:
        """Check if a column exists in a table."""
        try:
            cursor = conn.execute(f"PRAGMA table_info({table})")
            columns = [row[1] for row in cursor.fetchall()]
            return column in columns
        except Exception:
            return False
    
    def _extract_conversations(
        self, 
        conn: sqlite3.Connection,
        export_path: Path,
        is_iphone: bool,
    ) -> Iterator[NormalizedConversation]:
        """Extract conversations with group photos (iPhone exports only)."""
        rows = conn.execute("""
            SELECT 
                c.ROWID as chat_id,
                c.guid as platform_id,
                c.display_name,
                c.style,
                c.chat_identifier,
                GROUP_CONCAT(h.id) as participants
            FROM chat c
            LEFT JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
            LEFT JOIN handle h ON chj.handle_id = h.ROWID
            WHERE EXISTS (
                SELECT 1 FROM chat_message_join cmj 
                WHERE cmj.chat_id = c.ROWID
            )
            GROUP BY c.ROWID
        """).fetchall()
        
        for row in rows:
            # Skip conversations with NULL chat_identifier (rare edge case)
            if not row['chat_identifier']:
                logger.warning(f"Skipping conversation ROWID {row['chat_id']} with NULL chat_identifier")
                continue
            
            is_group = row['style'] == 43  # 43 = group, 45 = DM
            
            participants = []
            if row['participants']:
                participants = [p.strip() for p in row['participants'].split(',') if p.strip()]
            
            # Use display_name for groups, None for DMs
            name = row['display_name'] if is_group else None
            
            # Extract group photo for iPhone exports (only group chats have custom photos)
            photo_data = None
            if is_group and is_iphone:
                photo_data = self._extract_group_photo(export_path, row['chat_identifier'])
            
            # Use chat_identifier as platform_id for stable cross-export identity
            # (ROWID is not stable across different iMessage exports)
            yield NormalizedConversation(
                platform=Platform.IMESSAGE,
                platform_id=row['chat_identifier'],
                name=name,
                is_group=is_group,
                photo_data=photo_data,
                participant_identifiers=participants,
            )
    
    def _extract_messages(
        self,
        conn: sqlite3.Connection,
        attachments_base: Path,
        is_iphone: bool,
        has_date_edited: bool,
        has_associated_emoji: bool,
        has_other_handle: bool,
        has_attributed_body: bool,
        has_message_summary_info: bool,
        has_payload_data: bool,
        optional_columns: dict[str, bool],
    ) -> Iterator[NormalizedMessage]:
        """Extract messages."""
        # Build query with optional columns
        date_edited_col = "m.date_edited," if has_date_edited else "0 as date_edited,"
        emoji_col = "m.associated_message_emoji," if has_associated_emoji else "NULL as associated_message_emoji,"
        attributed_body_col = "m.attributedBody," if has_attributed_body else "NULL as attributedBody,"
        message_summary_info_col = "m.message_summary_info," if has_message_summary_info else "NULL as message_summary_info,"
        payload_data_col = "m.payload_data," if has_payload_data else "NULL as payload_data,"
        
        optional_cols = "\n".join(
            f"m.{column}," if exists else f"NULL as {column},"
            for column, exists in optional_columns.items()
        )
        
        # other_handle contains the actor for system messages (e.g., who changed the group name)
        if has_other_handle:
            other_handle_cols = "m.other_handle, oh.id as other_handle_id"
            other_handle_join = "LEFT JOIN handle oh ON m.other_handle = oh.ROWID"
        else:
            other_handle_cols = "NULL as other_handle, NULL as other_handle_id"
            other_handle_join = ""
        
        query = f"""
            SELECT 
                m.ROWID,
                m.guid,
                m.text,
                {attributed_body_col}
                {message_summary_info_col}
                {payload_data_col}
                m.date,
                {date_edited_col}
                m.is_from_me,
                m.cache_has_attachments,
                m.associated_message_type,
                m.associated_message_guid,
                {emoji_col}
                m.balloon_bundle_id,
                m.item_type,
                {optional_cols}
                m.service,
                h.id as sender_id,
                cmj.chat_id,
                c.chat_identifier as conversation_identifier,
                {other_handle_cols}
            FROM message m
            LEFT JOIN handle h ON m.handle_id = h.ROWID
            LEFT JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
            LEFT JOIN chat c ON cmj.chat_id = c.ROWID
            {other_handle_join}
            ORDER BY m.date ASC
        """
        
        rows = conn.execute(query)
        
        # Two-pass import: buffer reactions and yield them after all non-reactions.
        # This ensures reaction targets exist before reactions are processed,
        # working around iCloud sync timestamp anomalies where reactions can have
        # timestamps earlier than their targets.
        deferred_reactions: list[NormalizedMessage] = []
        
        for row in rows:
            try:
                msg = self._parse_message(
                    row, 
                    conn, 
                    attachments_base, 
                    is_iphone,
                    has_associated_emoji,
                )
                if msg:
                    if msg.message_type == MessageType.REACTION:
                        deferred_reactions.append(msg)
                    else:
                        yield msg
            except Exception as e:
                logger.warning(f"Failed to parse message {row['guid']}: {e}")
        
        # Second pass: yield reactions after all targets are inserted
        for reaction in deferred_reactions:
            yield reaction
    
    def _parse_message(
        self,
        row: sqlite3.Row,
        conn: sqlite3.Connection,
        attachments_base: Path,
        is_iphone: bool,
        has_associated_emoji: bool,
    ) -> Optional[NormalizedMessage]:
        """Parse a single message row."""
        # Skip orphan messages or messages with NULL chat_identifier
        if row['chat_id'] is None or row['conversation_identifier'] is None:
            return None
        
        # Skip truly empty messages. Unsent messages, group events and messages
        # whose text is only in attributedBody can also be flagged is_empty.
        if (
            row['is_empty'] == 1
            and not row['text']
            and not row['cache_has_attachments']
            and not row['item_type']
            and not row['associated_message_type']
            and not row['balloon_bundle_id']
            and not decode_attributed_body(row['attributedBody'])[0]
            and not self._is_unsent_message(row['message_summary_info'])
        ):
            return None
        
        # Parse timestamp
        timestamp = self._parse_timestamp(row['date'])
        
        # Determine message type
        msg_type, system_action = self._determine_message_type(row)
        
        # Get sender identifier
        # For outgoing messages (is_from_me=1), sender_id may be None
        if row['is_from_me']:
            sender = "me"
        elif row['sender_id']:
            sender = row['sender_id']
        elif msg_type == MessageType.SYSTEM and row['other_handle_id']:
            # System messages (name change, participant actions) may have the actor
            # in other_handle instead of handle_id
            sender = row['other_handle_id']
        else:
            # System messages without identifiable sender - store without sender_identity
            # This is expected for some iMessage system events (e.g., participant left
            # where the handle was deleted)
            sender = None
        
        # Build raw metadata
        raw_metadata = {}
        if not row['date']:
            raw_metadata['timestamp_missing'] = True
        if msg_type == MessageType.SYSTEM:
            if row['item_type'] == 1 and row['other_handle_id']:
                # The person added or removed, as opposed to who did it
                raw_metadata['target_identifier'] = row['other_handle_id']
            if row['group_title']:
                raw_metadata['new_name'] = row['group_title']
        if row['date_edited'] and row['date_edited'] > 0:
            raw_metadata['edited'] = True
            raw_metadata['edit_timestamp'] = self._parse_timestamp(row['date_edited']).isoformat()
        if row['service']:
            raw_metadata['service'] = row['service']
        if row['balloon_bundle_id']:
            raw_metadata['balloon_bundle_id'] = row['balloon_bundle_id']
        
        # Handle reactions
        reaction_type = None
        reaction_target = None
        if msg_type == MessageType.REACTION:
            reaction_type = self._parse_reaction_type(row, has_associated_emoji)
            reaction_target = self._parse_reaction_target(row['associated_message_guid'])
            # Store raw associated_message_guid for debugging orphaned reactions
            if row['associated_message_guid']:
                raw_metadata['associated_message_guid'] = row['associated_message_guid']
        
        # Get attachments
        attachments = []
        if row['cache_has_attachments']:
            attachments = self._get_attachments(
                conn, row['ROWID'], attachments_base, is_iphone
            )
        
        # Extract text - prefer 'text' column, fall back to attributedBody, then payload_data
        # Helper to check if text is meaningful (not just whitespace or placeholder chars)
        def has_meaningful_text(t: Optional[str]) -> bool:
            if not t:
                return False
            # Strip whitespace, object replacement character (U+FFFC, used for inline attachments),
            # and Unicode replacement character (U+FFFD, indicates invalid/undecodable bytes)
            stripped = t.replace('\ufffc', '').replace('\ufffd', '').strip()
            return len(stripped) > 0
        
        text = row['text']
        if not has_meaningful_text(text) and row['attributedBody']:
            decoded_text, attr_metadata = decode_attributed_body(row['attributedBody'])
            if decoded_text is not None:
                text = decoded_text
                # Add attributedBody metadata to raw_metadata if present
                if attr_metadata:
                    raw_metadata['attributed_body'] = attr_metadata
            elif 'error' in attr_metadata:
                logger.debug(f"Failed to decode attributedBody for {row['guid']}: {attr_metadata['error']}")
        
        # For iMessage app messages (balloon_bundle_id set), try payload_data
        # This handles Apple Cash, GamePigeon, Fitness, etc. where content is in payload_data
        if not has_meaningful_text(text) and row['balloon_bundle_id'] and row['payload_data']:
            payload_text, payload_metadata = decode_payload_data(row['payload_data'])
            if payload_text:
                text = payload_text
            if payload_metadata:
                raw_metadata['app_message'] = payload_metadata
        
        return NormalizedMessage(
            platform=Platform.IMESSAGE,
            platform_id=row['guid'],
            conversation_id=row['conversation_identifier'],  # Use chat_identifier for stable cross-export identity
            sender_identifier=sender,
            timestamp=timestamp,
            message_type=msg_type,
            text=text,
            is_from_me=bool(row['is_from_me']),
            attachments=attachments,
            reaction_type=reaction_type,
            reaction_target_id=reaction_target,
            system_action=system_action,
            raw_metadata=raw_metadata if raw_metadata else {},
        )
    
    def _parse_timestamp(self, apple_timestamp: Optional[int]) -> datetime:
        """
        Convert an Apple Cocoa timestamp to a UTC datetime.
        
        Dates are nanoseconds since 2001, or seconds in older databases. A
        missing date becomes the Apple epoch, so it sorts first instead of
        posing as the newest message.
        """
        if not apple_timestamp:
            return APPLE_EPOCH
        
        if abs(apple_timestamp) < MAX_SECONDS_TIMESTAMP:
            return APPLE_EPOCH + timedelta(seconds=apple_timestamp)
        return APPLE_EPOCH + timedelta(microseconds=apple_timestamp // 1000)
    
    def _is_unsent_message(self, message_summary_info: Optional[bytes]) -> bool:
        """
        Check if message was unsent via "Undo Send" feature.
        
        The message_summary_info column contains a binary plist with an 'ust' key
        set to True for messages that were retracted by the sender.
        """
        if not message_summary_info:
            return False
        try:
            summary = plistlib.loads(message_summary_info)
            return summary.get('ust', False)
        except Exception:
            return False
    
    def _determine_message_type(
        self, 
        row: sqlite3.Row
    ) -> tuple[MessageType, Optional[SystemAction]]:
        """Determine message type and system action from row data."""
        associated_type = row['associated_message_type'] or 0
        
        # Reactions: 2000-2007 add, 3000-3007 remove
        if 2000 <= associated_type <= 2007 or 3000 <= associated_type <= 3007:
            return MessageType.REACTION, None
        
        # Unsent messages (Undo Send feature) - check before other types
        # These have ust=True in message_summary_info plist AND no content
        # The ust flag can be present on messages with content, so we must verify
        # the message is actually empty (no text, no attachments, no attributedBody)
        has_text = row['text'] is not None and len(str(row['text']).strip()) > 0
        has_attributed_body = row['attributedBody'] is not None
        has_attachments = row['cache_has_attachments'] == 1
        is_empty = not has_text and not has_attributed_body and not has_attachments
        if is_empty and self._is_unsent_message(row['message_summary_info']):
            return MessageType.SYSTEM, SystemAction.MESSAGE_UNSENT
        
        # System messages based on item_type
        item_type = row['item_type'] or 0
        if item_type in ITEM_TYPE_DEFAULTS:
            action_key = (item_type, row['group_action_type'] or 0)
            return MessageType.SYSTEM, GROUP_ACTION_MAP.get(
                action_key, ITEM_TYPE_DEFAULTS[item_type]
            )
        
        # Shares (URL previews, app content)
        if row['balloon_bundle_id']:
            return MessageType.SHARE, None
        
        # Audio messages
        if row['is_audio_message']:
            return MessageType.AUDIO, None
        
        # Media (has attachments but not audio)
        if row['cache_has_attachments']:
            return MessageType.MEDIA, None
        
        return MessageType.TEXT, None
    
    def _parse_reaction_type(self, row: sqlite3.Row, has_emoji: bool) -> str:
        """Parse reaction type from associated_message_type."""
        code = row['associated_message_type'] or 0
        
        # Remove reactions (3000-3007) map to same types with "remove_" prefix
        is_remove = code >= 3000
        if is_remove:
            code -= 1000
        
        prefix = "remove_" if is_remove else ""
        
        if code == 2006:
            # Custom emoji
            emoji = row['associated_message_emoji'] if has_emoji else None
            if emoji:
                return f"{prefix}emoji:{emoji}"
            return f"{prefix}emoji:unknown"
        
        base_type = REACTION_CODES.get(code, "unknown")
        return f"{prefix}{base_type}" if is_remove else base_type
    
    def _parse_reaction_target(self, associated_guid: Optional[str]) -> Optional[str]:
        """Parse target message GUID from associated_message_guid."""
        if not associated_guid:
            return None
        
        # Format: "p:0/00000000-0000-0000-0000-000000000000"
        # Or just the GUID directly
        if '/' in associated_guid:
            return associated_guid.split('/')[-1]
        
        # Handle "bp:" prefix too
        if ':' in associated_guid and '/' not in associated_guid:
            return associated_guid.split(':')[-1]
        
        return associated_guid
    
    def _get_attachments(
        self,
        conn: sqlite3.Connection,
        message_rowid: int,
        attachments_base: Path,
        is_iphone: bool,
    ) -> list[AttachmentRef]:
        """Get attachments for a message."""
        attachments = []
        
        rows = conn.execute("""
            SELECT a.filename, a.mime_type, a.transfer_name, a.is_sticker
            FROM attachment a
            JOIN message_attachment_join maj ON a.ROWID = maj.attachment_id
            WHERE maj.message_id = ?
        """, (message_rowid,)).fetchall()
        
        for row in rows:
            filename = row['filename']
            if not filename:
                continue
            
            # Resolve path
            source_path = self._resolve_attachment_path(
                filename, attachments_base, is_iphone
            )
            
            # Determine original filename
            original_name = row['transfer_name']
            if not original_name and source_path:
                original_name = source_path.name
            
            attachments.append(AttachmentRef(
                source_path=source_path,
                original_filename=original_name or "unknown",
                mime_type=row['mime_type'],
            ))
        
        return attachments
    
    def _resolve_attachment_path(
        self,
        db_path: str,
        attachments_base: Path,
        is_iphone: bool,
    ) -> Path:
        """Resolve attachment path from database path.

        The name can have another letter case on disk. If there is no such file, this
        is the path where it should be.
        """
        path = self._expected_attachment_path(db_path, attachments_base, is_iphone)
        return find_file(path) or path

    @staticmethod
    def _expected_attachment_path(
        db_path: str,
        attachments_base: Path,
        is_iphone: bool,
    ) -> Path:
        # DB stores paths like:
        # Mac: ~/Library/Messages/Attachments/...
        # iPhone: ~/Library/SMS/Attachments/...
        
        # Normalize path separators
        db_path = db_path.replace('\\', '/')
        
        if is_iphone:
            # iPhone: ~/Library/SMS/Attachments/... -> {export}/SMS/Attachments/...
            if "~/Library/SMS/" in db_path:
                relative = db_path.replace("~/Library/SMS/", "")
                return attachments_base / relative
            elif "/Library/SMS/" in db_path:
                # Sometimes paths are absolute
                idx = db_path.find("/Library/SMS/")
                relative = db_path[idx + len("/Library/SMS/"):]
                return attachments_base / relative
        else:
            # Mac: ~/Library/Messages/Attachments/... -> {export}/Attachments/...
            if "~/Library/Messages/" in db_path:
                relative = db_path.replace("~/Library/Messages/", "")
                return attachments_base / relative
            elif "/Library/Messages/" in db_path:
                idx = db_path.find("/Library/Messages/")
                relative = db_path[idx + len("/Library/Messages/"):]
                return attachments_base / relative
        
        # Fallback: try to use as relative path
        if db_path.startswith("~/"):
            db_path = db_path[2:]
        
        return attachments_base / db_path

