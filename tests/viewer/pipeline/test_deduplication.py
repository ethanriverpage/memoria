"""Unit tests for deduplication logic."""

from datetime import datetime, timezone
from pathlib import Path

from viewer.db.enums import Platform, MessageType
from viewer.processors.types import NormalizedMessage, AttachmentRef
from viewer.pipeline.deduplication import (
    DeduplicationEngine,
    DuplicateAction,
    get_dedup_engine,
)


def create_test_message(
    platform: Platform = Platform.IMESSAGE,
    platform_id: str = "test-guid-123",
    conversation_id: str = "conv-1",
    sender: str = "+15551234567",
    text: str = "Hello, world!",
    is_from_me: bool = False,
    raw_metadata: dict = None,
    timestamp: datetime = None,
    message_type: MessageType = MessageType.TEXT,
    reaction_type: str = None,
    attachments: list = None,
) -> NormalizedMessage:
    """Create a test message with sensible defaults."""
    return NormalizedMessage(
        platform=platform,
        platform_id=platform_id,
        conversation_id=conversation_id,
        sender_identifier=sender,
        timestamp=timestamp or datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
        message_type=message_type,
        text=text,
        is_from_me=is_from_me,
        raw_metadata=raw_metadata or {},
        reaction_type=reaction_type,
        attachments=attachments or [],
    )


class TestDeduplicationEngine:
    """Tests for DeduplicationEngine class."""
    
    def test_canonical_id_dedup_first_message_inserted(self):
        """Test that first message with a canonical ID is inserted."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True  # Bypass DB loading
        
        msg = create_test_message(platform_id="ABC123")
        canonical_id = msg.generate_canonical_id()
        
        result = engine.check_duplicate(msg, canonical_id)
        
        assert result.is_duplicate is False
        assert result.action == DuplicateAction.INSERT
    
    def test_canonical_id_dedup_duplicate_skipped(self):
        """Test that same canonical ID is detected as duplicate."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        msg = create_test_message(platform_id="ABC123")
        canonical_id = msg.generate_canonical_id()
        
        # First check - should insert
        result1 = engine.check_duplicate(msg, canonical_id)
        assert result1.action == DuplicateAction.INSERT
        
        # Register as inserted
        engine.register_inserted(canonical_id)
        
        # Second check - should skip
        result2 = engine.check_duplicate(msg, canonical_id)
        assert result2.is_duplicate is True
        assert result2.action == DuplicateAction.SKIP
        assert "already exists" in result2.reason
    
    def test_cross_account_dedup_for_group_received_messages(self):
        """Test cross-account group message deduplication for received messages.
        
        Scenario: Same group chat message received by two different accounts.
        The conversation_id differs per account export, but the dedup_key
        should match based on content/sender/timestamp.
        
        Cross-account dedup only applies ACROSS different exports, not within
        the same export.
        """
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        # Create two messages with same content from same sender
        # but different conversation IDs (simulating different account exports)
        base_time = datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc)
        
        # Message as received by account 1 (export-1)
        msg1 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id="msg-1",
            conversation_id="group-chat-account1",  # Different conversation ID per account
            sender="alice",
            text="Hello group!",
            is_from_me=False,
            timestamp=base_time,
        )
        
        # Same message as received by account 2 (export-2)
        msg2 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id="msg-2",
            conversation_id="group-chat-account2",  # Different conversation ID per account
            sender="alice",
            text="Hello group!",
            is_from_me=False,
            timestamp=base_time,
        )
        
        canonical_id1 = msg1.generate_canonical_id()
        canonical_id2 = msg2.generate_canonical_id()
        
        # Canonical IDs should be different (different conversation_id)
        assert canonical_id1 != canonical_id2
        
        # First message from export-1 - should insert with dedup_key
        result1 = engine.check_duplicate(msg1, canonical_id1, is_group=True, export_id="export-1")
        assert result1.action == DuplicateAction.INSERT
        assert result1.dedup_key is not None
        
        engine.register_inserted(canonical_id1, result1.dedup_key, export_id="export-1")
        
        # Second message from DIFFERENT export (export-2) - should be detected as cross-account duplicate
        # because the dedup_key matches (same sender, content, timestamp) AND it's from a different export
        result2 = engine.check_duplicate(msg2, canonical_id2, is_group=True, export_id="export-2")
        assert result2.is_duplicate is True
        assert result2.action == DuplicateAction.SKIP
        assert "Cross-account" in result2.reason
    
    def test_same_export_no_false_positive_dedup(self):
        """Test that messages within same export are NOT deduplicated via dedup_key.
        
        This prevents false positives when multiple photos/messages are sent
        in the same minute within the same conversation.
        """
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        base_time = datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc)
        
        # Two messages with same sender, empty text (like two photos), same minute
        # but different GUIDs - from the SAME export
        msg1 = create_test_message(
            platform=Platform.IMESSAGE,
            platform_id="guid-photo-1",
            conversation_id="group-chat",
            sender="+15551234567",
            text="",  # Empty text (attachment)
            is_from_me=False,
            timestamp=base_time,
        )
        
        msg2 = create_test_message(
            platform=Platform.IMESSAGE,
            platform_id="guid-photo-2",  # Different GUID = different message
            conversation_id="group-chat",
            sender="+15551234567",
            text="",  # Same empty text
            is_from_me=False,
            timestamp=datetime(2024, 1, 15, 12, 30, 30, tzinfo=timezone.utc),  # Same minute
        )
        
        canonical_id1 = msg1.generate_canonical_id()
        canonical_id2 = msg2.generate_canonical_id()
        
        # These should have different canonical IDs (different platform_id/GUID)
        assert canonical_id1 != canonical_id2
        
        # First message from export-1
        result1 = engine.check_duplicate(msg1, canonical_id1, is_group=True, export_id="export-1")
        assert result1.action == DuplicateAction.INSERT
        assert result1.dedup_key is not None
        
        engine.register_inserted(canonical_id1, result1.dedup_key, export_id="export-1")
        
        # Second message from SAME export - should NOT be deduplicated
        # even though the dedup_key would match
        result2 = engine.check_duplicate(msg2, canonical_id2, is_group=True, export_id="export-1")
        assert result2.is_duplicate is False  # NOT a duplicate within same export
        assert result2.action == DuplicateAction.INSERT
        assert result2.dedup_key is not None  # Still gets a dedup_key for future cross-export matching
    
    def test_sent_messages_never_deduped(self):
        """Test that sent messages are never deduplicated via dedup_key.
        
        Scenario: User sends the same message from two different accounts
        to the same group chat. Both should be kept (different sender context).
        """
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        base_time = datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc)
        
        # Sent message from account 1
        msg1 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id="msg-1",
            conversation_id="group-from-account1",
            sender="@myaccount1",  # Different sender identity per account
            text="Hello everyone!",
            is_from_me=True,
            timestamp=base_time,
        )
        
        # Same message sent from account 2
        msg2 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id="msg-2",
            conversation_id="group-from-account2",
            sender="@myaccount2",  # Different sender identity per account
            text="Hello everyone!",
            is_from_me=True,
            timestamp=base_time,
        )
        
        canonical_id1 = msg1.generate_canonical_id()
        canonical_id2 = msg2.generate_canonical_id()
        
        # Canonical IDs should be different (different sender/conversation)
        assert canonical_id1 != canonical_id2
        
        # First message
        result1 = engine.check_duplicate(msg1, canonical_id1, is_group=True)
        assert result1.action == DuplicateAction.INSERT
        assert result1.dedup_key is None  # No dedup_key for sent messages
        
        engine.register_inserted(canonical_id1)
        
        # Second message - should NOT be deduplicated (sent messages are unique per account)
        result2 = engine.check_duplicate(msg2, canonical_id2, is_group=True)
        assert result2.action == DuplicateAction.INSERT
        assert result2.dedup_key is None
    
    def test_non_group_messages_no_dedup_key(self):
        """Test that non-group messages don't get dedup_key."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        msg = create_test_message(
            platform=Platform.IMESSAGE,
            sender="friend",
            text="Private message",
            is_from_me=False,
        )
        
        canonical_id = msg.generate_canonical_id()
        
        # Not a group chat
        result = engine.check_duplicate(msg, canonical_id, is_group=False)
        assert result.action == DuplicateAction.INSERT
        assert result.dedup_key is None

    def test_reactions_no_dedup_key(self):
        """Test that reaction messages don't get dedup_key.

        Reactions don't participate in cross-account deduplication because:
        1. They're tied to parent messages and lack stable cross-account identifiers
        2. Their dedup_key would hash empty text (reactions have no text content),
           causing collisions with parents and other reactions
        """
        engine = DeduplicationEngine()
        engine._cache_loaded = True

        base_time = datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc)

        # Create a parent message (media with no text)
        parent_msg = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="group-chat",
            sender="alice",
            text=None,  # Media message with no text
            is_from_me=False,
            timestamp=base_time,
            message_type=MessageType.MEDIA,
        )

        # Create a reaction to that message from the same sender at the same time
        reaction_msg = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="group-chat",
            sender="alice",  # Same sender - reacted to their own message
            text=None,  # Reactions have no text
            is_from_me=False,
            timestamp=base_time,  # Same timestamp
            message_type=MessageType.REACTION,
            reaction_type="emoji:heart",
            raw_metadata={"parent_timestamp": base_time.isoformat()},
        )

        parent_id = parent_msg.generate_canonical_id()
        reaction_id = reaction_msg.generate_canonical_id()

        # Canonical IDs should be different (reaction includes reaction_type in hash)
        assert parent_id != reaction_id

        # Parent message gets dedup_key (it's a regular group received message)
        parent_result = engine.check_duplicate(
            parent_msg, parent_id, is_group=True, export_id="export-1"
        )
        assert parent_result.action == DuplicateAction.INSERT
        assert parent_result.dedup_key is not None

        engine.register_inserted(parent_id, parent_result.dedup_key, "export-1")

        # Reaction message should NOT get dedup_key
        reaction_result = engine.check_duplicate(
            reaction_msg, reaction_id, is_group=True, export_id="export-1"
        )
        assert reaction_result.action == DuplicateAction.INSERT
        assert reaction_result.dedup_key is None  # No dedup_key for reactions
    
    def test_imessage_edit_creates_version(self):
        """Test that iMessage edits create version records."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        # Original message
        original = create_test_message(
            platform=Platform.IMESSAGE,
            platform_id="guid-original",
            text="Original text",
        )
        
        original_id = original.generate_canonical_id()
        engine.register_inserted(original_id)
        
        # Edit with edit_version metadata
        edit = create_test_message(
            platform=Platform.IMESSAGE,
            platform_id="guid-original",
            text="Edited text",
            raw_metadata={"edit_version": 2},
        )
        
        result = engine.check_duplicate(edit, original_id)
        
        assert result.is_duplicate is False
        assert result.action == DuplicateAction.INSERT_VERSION
        assert result.new_id == f"{original_id}:v2"
        assert "version 2" in result.reason
    
    def test_imessage_edit_increments_version(self):
        """Test that multiple iMessage edits get incrementing versions."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        base_id = "imessage:guid-original"
        
        # Register original and v2
        engine.register_inserted(base_id)
        engine.register_inserted(f"{base_id}:v2")
        
        # New edit should get v3
        edit = create_test_message(
            platform=Platform.IMESSAGE,
            platform_id="guid-original",
            text="Third version",
            raw_metadata={"edit_version": 3},
        )
        
        result = engine.check_duplicate(edit, base_id)
        
        assert result.action == DuplicateAction.INSERT_VERSION
        assert result.new_id == f"{base_id}:v3"
    
    def test_dedup_key_generation_consistent(self):
        """Test that dedup_key generation is consistent for same message."""
        engine = DeduplicationEngine()
        
        msg = create_test_message(
            platform=Platform.SNAPCHAT,
            conversation_id="conv-123",
            sender="friend",
            text="Same content",
            timestamp=datetime(2024, 1, 15, 12, 30, 45, tzinfo=timezone.utc),
        )
        
        key1 = engine._generate_dedup_key(msg)
        key2 = engine._generate_dedup_key(msg)
        
        assert key1 == key2
        assert "snapchat" in key1
        assert "friend" in key1
        # Note: conversation_id is NOT in dedup_key (for cross-account dedup)
    
    def test_dedup_key_minute_precision(self):
        """Test that timestamps within same minute generate same dedup_key.
        
        Note: This only applies to non-iMessage platforms. iMessage uses
        microsecond precision to avoid collisions.
        """
        engine = DeduplicationEngine()
        
        # Two messages 30 seconds apart (using Snapchat, not iMessage)
        msg1 = create_test_message(
            platform=Platform.SNAPCHAT,
            conversation_id="conv-123",
            sender="friend",
            text="Same content",
            timestamp=datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc),
        )
        
        msg2 = create_test_message(
            platform=Platform.SNAPCHAT,
            conversation_id="conv-123",
            sender="friend",
            text="Same content",
            timestamp=datetime(2024, 1, 15, 12, 30, 30, tzinfo=timezone.utc),
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        assert key1 == key2  # Same minute = same key
    
    def test_imessage_dedup_key_microsecond_precision(self):
        """Test that iMessage uses microsecond precision for dedup_key.
        
        iMessage timestamps have nanosecond precision from the source database.
        Using microsecond precision avoids collisions from identical content
        like U+FFFC inline attachments or empty system messages.
        """
        engine = DeduplicationEngine()
        
        # Two iMessage messages with same content but different microseconds
        msg1 = create_test_message(
            platform=Platform.IMESSAGE,
            conversation_id="group-chat",
            sender="+15551234567",
            text="\ufffc",  # Object replacement character (inline attachment)
            timestamp=datetime(2024, 1, 15, 12, 30, 1, 123456, tzinfo=timezone.utc),
        )
        
        msg2 = create_test_message(
            platform=Platform.IMESSAGE,
            conversation_id="group-chat",
            sender="+15551234567",
            text="\ufffc",  # Same content
            timestamp=datetime(2024, 1, 15, 12, 30, 1, 789012, tzinfo=timezone.utc),  # Same second, different microseconds
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        # Should have different dedup_keys due to microsecond precision
        assert key1 != key2
        # Should contain microsecond timestamp (YYYYMMDDHHMMSSXXXXXX)
        assert "20240115123001123456" in key1
        assert "20240115123001789012" in key2
    
    def test_imessage_system_messages_unique_dedup_key(self):
        """Test that iMessage system messages with empty text get unique dedup_keys.
        
        System messages (participant added/removed) have empty text, which would
        all hash to the same content. Microsecond precision ensures uniqueness.
        """
        engine = DeduplicationEngine()
        
        # Two system messages with empty text at different microseconds
        msg1 = create_test_message(
            platform=Platform.IMESSAGE,
            conversation_id="group-chat",
            sender="+15551234567",
            text="",  # Empty text (system message)
            message_type=MessageType.SYSTEM,
            timestamp=datetime(2024, 1, 15, 12, 30, 22, 4365, tzinfo=timezone.utc),
        )
        
        msg2 = create_test_message(
            platform=Platform.IMESSAGE,
            conversation_id="group-chat",
            sender="+15551234567",
            text="",  # Same empty text
            message_type=MessageType.SYSTEM,
            timestamp=datetime(2024, 1, 15, 12, 30, 22, 74544, tzinfo=timezone.utc),  # Same second, different microseconds
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        # Should have different dedup_keys despite same empty content
        assert key1 != key2

    def test_google_chat_dedup_key_second_precision(self):
        """Test that Google Chat uses second precision for dedup_key.

        Google Chat timestamps have second-level precision from the source export.
        Using second precision avoids collisions from identical rapid messages
        like "lol", "ok", "+1" sent within the same minute.
        """
        engine = DeduplicationEngine()

        # Two Google Chat messages with same content but different seconds
        msg1 = create_test_message(
            platform=Platform.GOOGLE_CHAT,
            conversation_id="group-chat",
            sender="user@gmail.com",
            text="lol",  # Common repeated message
            timestamp=datetime(2024, 1, 15, 12, 30, 1, tzinfo=timezone.utc),
        )

        msg2 = create_test_message(
            platform=Platform.GOOGLE_CHAT,
            conversation_id="group-chat",
            sender="user@gmail.com",
            text="lol",  # Same content
            timestamp=datetime(2024, 1, 15, 12, 30, 5, tzinfo=timezone.utc),  # Same minute, different second
        )

        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)

        # Should have different dedup_keys due to second precision
        assert key1 != key2
        # Should contain second-level timestamp (YYYYMMDDHHMMSS)
        assert "20240115123001" in key1
        assert "20240115123005" in key2

    def test_google_chat_same_second_same_dedup_key(self):
        """Test that Google Chat messages in the same second get the same dedup_key.

        This allows cross-account deduplication for messages with matching timestamps.
        """
        engine = DeduplicationEngine()

        # Two messages with same content at exact same second (simulating cross-account)
        msg1 = create_test_message(
            platform=Platform.GOOGLE_CHAT,
            conversation_id="group-chat-account1",  # Different conv_id per export
            sender="user@gmail.com",
            text="Hello everyone!",
            timestamp=datetime(2024, 1, 15, 12, 30, 30, tzinfo=timezone.utc),
        )

        msg2 = create_test_message(
            platform=Platform.GOOGLE_CHAT,
            conversation_id="group-chat-account2",  # Different conv_id per export
            sender="user@gmail.com",
            text="Hello everyone!",  # Same content
            timestamp=datetime(2024, 1, 15, 12, 30, 30, tzinfo=timezone.utc),  # Same second
        )

        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)

        # Should have same dedup_key (conv_id not included, same timestamp and content)
        assert key1 == key2

    def test_dedup_key_different_content(self):
        """Test that different content generates different dedup_key."""
        engine = DeduplicationEngine()
        
        msg1 = create_test_message(
            platform=Platform.SNAPCHAT,
            conversation_id="conv-123",
            sender="friend",
            text="Content A",
            timestamp=datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc),
        )
        
        msg2 = create_test_message(
            platform=Platform.SNAPCHAT,
            conversation_id="conv-123",
            sender="friend",
            text="Content B",
            timestamp=datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc),
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        assert key1 != key2  # Different content = different key
    
    def test_media_messages_with_microsecond_timestamps_unique_dedup_key(self):
        """Test that media messages with microsecond timestamps get unique dedup_keys.
        
        Snapchat provides microsecond timestamps which should be used for media
        messages without text to avoid false positive deduplication.
        """
        engine = DeduplicationEngine()
        
        # Two photos sent in same minute, different microsecond timestamps
        # (Snapchat provides Created(microseconds) field)
        msg1 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,  # Media without text
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 1, tzinfo=timezone.utc),
            raw_metadata={"timestamp_micros": 1705322401123456},  # Microsecond precision
        )
        
        msg2 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,  # Same - no text
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 6, tzinfo=timezone.utc),
            raw_metadata={"timestamp_micros": 1705322406789012},  # Different microseconds
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        # Should have different dedup_keys because of different microsecond timestamps
        assert key1 != key2
        # Both should contain the microsecond timestamp
        assert "1705322401123456" in key1
        assert "1705322406789012" in key2
    
    def test_media_messages_with_attachments_unique_dedup_key(self):
        """Test that media messages use attachment filenames for unique dedup_keys.
        
        For platforms without microsecond timestamps (like Instagram), attachment
        filenames are used to differentiate multiple photos sent in the same minute.
        """
        engine = DeduplicationEngine()
        
        # Two photos sent in same minute with different filenames
        msg1 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,  # Media without text
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc),
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/photo1.jpg"),
                    original_filename="1234567890.jpg",
                )
            ],
        )
        
        msg2 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,  # Same - no text
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc),
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/photo2.jpg"),
                    original_filename="0987654321.jpg",  # Different filename
                )
            ],
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        # Should have different dedup_keys due to different attachment filenames
        assert key1 != key2
    
    def test_media_messages_same_attachment_same_dedup_key(self):
        """Test that media messages with same attachment get same dedup_key.
        
        Cross-account dedup should work: same photo received in two different
        account exports should have the same dedup_key.
        """
        engine = DeduplicationEngine()
        
        # Same photo in different conversation IDs (different account exports)
        msg1 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-account1",  # Different conv_id per export
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc),
            attachments=[
                AttachmentRef(
                    source_path=Path("/export1/photo.jpg"),
                    original_filename="1234567890.jpg",  # Same filename
                )
            ],
        )
        
        msg2 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-account2",  # Different conv_id per export
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 0, tzinfo=timezone.utc),
            attachments=[
                AttachmentRef(
                    source_path=Path("/export2/photo.jpg"),  # Different path
                    original_filename="1234567890.jpg",  # Same filename
                )
            ],
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        # Should have same dedup_key (conv_id not included, same attachment filename)
        assert key1 == key2
    
    def test_media_messages_without_attachments_use_second_precision(self):
        """Test that media messages without attachments fall back to second precision.
        
        For media messages that don't have attachment info (e.g., snap_history),
        use second-level timestamp precision as a fallback.
        """
        engine = DeduplicationEngine()
        
        # Media messages without attachments (e.g., from snap_history)
        msg1 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 1, tzinfo=timezone.utc),
            # No timestamp_micros, no attachments
        )
        
        msg2 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 6, tzinfo=timezone.utc),
            # No timestamp_micros, no attachments - different second
        )
        
        key1 = engine._generate_dedup_key(msg1)
        key2 = engine._generate_dedup_key(msg2)
        
        # Should have different keys due to different seconds
        assert key1 != key2
        # Should use second-level precision (YYYYMMDDHHMMSS)
        assert "20240115123001" in key1
        assert "20240115123006" in key2
    
    def test_register_inserted_updates_cache(self):
        """Test that register_inserted updates both caches."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        canonical_id = "test:123"
        dedup_key = "test:dedup:key"
        export_id = "export-1"
        
        assert canonical_id not in engine._id_cache
        assert dedup_key not in engine._dedup_key_to_export
        
        engine.register_inserted(canonical_id, dedup_key, export_id)
        
        assert canonical_id in engine._id_cache
        assert dedup_key in engine._dedup_key_to_export
        assert engine._dedup_key_to_export[dedup_key] == export_id
    
    def test_register_inserted_without_dedup_key(self):
        """Test that register_inserted works without dedup_key."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        canonical_id = "test:456"
        
        engine.register_inserted(canonical_id)
        
        assert canonical_id in engine._id_cache
    
    def test_clear_cache(self):
        """Test that clear_cache empties both caches."""
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        engine._id_cache = {"id1", "id2"}
        engine._dedup_key_to_export = {"key1": "export-1", "key2": "export-2"}
        
        engine.clear_cache()
        
        assert len(engine._id_cache) == 0
        assert len(engine._dedup_key_to_export) == 0
        assert engine._cache_loaded is False


class TestCanonicalIdGeneration:
    """Tests for canonical ID generation to prevent within-export data loss."""

    def test_instagram_media_same_minute_different_canonical_ids(self):
        """Test that Instagram media messages in same minute get unique canonical IDs.

        This prevents data loss when someone sends multiple photos in quick succession.
        """
        # Two photos sent in same minute with different filenames
        msg1 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,  # Media without text
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 5, tzinfo=timezone.utc),
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/photo1.jpg"),
                    original_filename="photo_001.jpg",
                )
            ],
        )

        msg2 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,  # Same - no text
            message_type=MessageType.MEDIA,
            timestamp=datetime(2024, 1, 15, 12, 30, 45, tzinfo=timezone.utc),  # Same minute
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/photo2.jpg"),
                    original_filename="photo_002.jpg",  # Different filename
                )
            ],
        )

        id1 = msg1.generate_canonical_id()
        id2 = msg2.generate_canonical_id()

        # Should have different canonical IDs
        assert id1 != id2
        # Both should use second-level precision (YYYYMMDDHHMMSS)
        assert "20240115123005" in id1
        assert "20240115123045" in id2

    def test_instagram_media_same_second_different_attachments(self):
        """Test that Instagram media with different attachments get unique IDs.

        Even at same timestamp, different attachment filenames should produce
        different canonical IDs.
        """
        timestamp = datetime(2024, 1, 15, 12, 30, 30, tzinfo=timezone.utc)

        msg1 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=timestamp,
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/a.jpg"),
                    original_filename="IMG_0001.jpg",
                )
            ],
        )

        msg2 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=timestamp,  # Exact same timestamp
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/b.jpg"),
                    original_filename="IMG_0002.jpg",  # Different filename
                )
            ],
        )

        id1 = msg1.generate_canonical_id()
        id2 = msg2.generate_canonical_id()

        # Should have different canonical IDs due to different attachment filenames
        assert id1 != id2

    def test_instagram_text_messages_use_minute_precision(self):
        """Test that Instagram text messages still use minute precision.

        Only media messages need second precision; text messages use content hash.
        """
        msg1 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text="Hello!",
            message_type=MessageType.TEXT,
            timestamp=datetime(2024, 1, 15, 12, 30, 5, tzinfo=timezone.utc),
        )

        msg2 = create_test_message(
            platform=Platform.INSTAGRAM,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text="Hello!",  # Same text
            message_type=MessageType.TEXT,
            timestamp=datetime(2024, 1, 15, 12, 30, 55, tzinfo=timezone.utc),  # Same minute
        )

        id1 = msg1.generate_canonical_id()
        id2 = msg2.generate_canonical_id()

        # Should have same canonical ID (minute precision, same content)
        assert id1 == id2
        # Should use minute precision (YYYYMMDDHHMM)
        assert "202401151230" in id1
        assert "202401151230" in id2

    def test_snapchat_media_with_attachments_unique_ids(self):
        """Test that Snapchat media messages use attachment filenames in canonical ID."""
        timestamp = datetime(2024, 1, 15, 12, 30, 30, tzinfo=timezone.utc)
        timestamp_micros = int(timestamp.timestamp() * 1_000_000)

        msg1 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=timestamp,
            raw_metadata={"timestamp_micros": timestamp_micros},
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/snap1.jpg"),
                    original_filename="snap_001.jpg",
                )
            ],
        )

        msg2 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text=None,
            message_type=MessageType.MEDIA,
            timestamp=timestamp,  # Same timestamp
            raw_metadata={"timestamp_micros": timestamp_micros},  # Same micros
            attachments=[
                AttachmentRef(
                    source_path=Path("/tmp/snap2.jpg"),
                    original_filename="snap_002.jpg",  # Different filename
                )
            ],
        )

        id1 = msg1.generate_canonical_id()
        id2 = msg2.generate_canonical_id()

        # Should have different canonical IDs due to different attachment filenames
        assert id1 != id2

    def test_snapchat_text_messages_use_text_hash(self):
        """Test that Snapchat text messages still use text content in hash."""
        timestamp = datetime(2024, 1, 15, 12, 30, 30, tzinfo=timezone.utc)
        timestamp_micros = int(timestamp.timestamp() * 1_000_000)

        msg1 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text="Hello!",
            message_type=MessageType.TEXT,
            timestamp=timestamp,
            raw_metadata={"timestamp_micros": timestamp_micros},
        )

        msg2 = create_test_message(
            platform=Platform.SNAPCHAT,
            platform_id=None,
            conversation_id="conv-123",
            sender="friend",
            text="Goodbye!",  # Different text
            message_type=MessageType.TEXT,
            timestamp=timestamp,  # Same timestamp
            raw_metadata={"timestamp_micros": timestamp_micros},
        )

        id1 = msg1.generate_canonical_id()
        id2 = msg2.generate_canonical_id()

        # Should have different canonical IDs due to different text content
        assert id1 != id2


class TestGetDedupEngine:
    """Tests for get_dedup_engine singleton."""
    
    def test_get_dedup_engine_returns_same_instance(self):
        """Test that get_dedup_engine returns singleton."""
        # Reset singleton for test
        import viewer.pipeline.deduplication as dedup_module
        dedup_module._dedup_engine = None
        
        engine1 = get_dedup_engine()
        engine2 = get_dedup_engine()
        
        assert engine1 is engine2

