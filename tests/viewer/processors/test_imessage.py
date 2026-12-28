"""Unit tests for iMessage processor."""

import sqlite3
from datetime import datetime, timezone
from unittest.mock import MagicMock

from viewer.processors.imessage import IMessageProcessor
from viewer.processors.types import NormalizedMessage, NormalizedConversation
from viewer.db.enums import Platform, MessageType, SystemAction


class TestIMessageProcessorDetection:
    """Tests for iMessage export detection."""
    
    def test_detects_mac_export(self, mock_imessage_export):
        """Test detection of Mac iMessage export."""
        processor = IMessageProcessor()
        
        can_handle, confidence = processor.detect(mock_imessage_export)
        
        assert can_handle is True
        assert confidence == 1.0
    
    def test_detects_iphone_export(self, tmp_path):
        """Test detection of iPhone iMessage export."""
        sms_dir = tmp_path / "SMS"
        sms_dir.mkdir()
        
        # Create minimal valid iMessage database with required chat table
        db_path = sms_dir / "sms.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE chat (ROWID INTEGER PRIMARY KEY)")
        conn.close()
        
        processor = IMessageProcessor()
        
        can_handle, confidence = processor.detect(tmp_path)
        
        assert can_handle is True
        assert confidence == 1.0
    
    def test_rejects_non_imessage_export(self, tmp_path):
        """Test that non-iMessage exports are rejected."""
        # Create a non-iMessage directory
        (tmp_path / "some_file.txt").touch()
        
        processor = IMessageProcessor()
        
        can_handle, confidence = processor.detect(tmp_path)
        
        assert can_handle is False
        assert confidence == 0.0


class TestIMessageProcessorPlatformName:
    """Tests for iMessage processor platform name."""
    
    def test_platform_name_is_imessage(self):
        """Test that platform_name returns 'iMessage'."""
        processor = IMessageProcessor()
        
        assert processor.platform_name == "iMessage"


class TestIMessageProcessorEstimateCount:
    """Tests for message count estimation."""
    
    def test_estimate_count_returns_message_count(self, mock_imessage_export):
        """Test that estimate_count returns correct count."""
        processor = IMessageProcessor()
        
        count = processor.estimate_count(mock_imessage_export)
        
        assert count == 1  # Our mock has 1 message
    
    def test_estimate_count_returns_zero_for_invalid_path(self, tmp_path):
        """Test that estimate_count returns 0 for invalid export."""
        processor = IMessageProcessor()
        
        count = processor.estimate_count(tmp_path)
        
        assert count == 0


class TestIMessageProcessorMeIdentity:
    """Tests for "me" identity detection."""
    
    def test_get_me_identity_returns_identity(self, mock_imessage_export):
        """Test that get_me_identity returns MeIdentity for valid export."""
        # Add an outgoing message to the mock export
        db_path = mock_imessage_export / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.execute("""
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (2, 'msg-guid-2', 'My reply', 695000000000000000, 0, 1, NULL, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0)
        """)
        conn.execute("INSERT INTO chat_message_join VALUES (1, 2)")
        conn.commit()
        conn.close()
        
        processor = IMessageProcessor()
        
        me = processor.get_me_identity(mock_imessage_export)
        
        assert me is not None
        assert me.platform == Platform.IMESSAGE
        assert me.identifier == "me"
    
    def test_get_me_identity_returns_none_for_no_outgoing(self, tmp_path):
        """Test that get_me_identity returns None when no outgoing messages."""
        # Create a DB with only incoming messages
        db_path = tmp_path / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE message (ROWID INTEGER PRIMARY KEY, is_from_me INTEGER);
            INSERT INTO message VALUES (1, 0);
        """)
        conn.close()
        
        processor = IMessageProcessor()
        
        me = processor.get_me_identity(tmp_path)
        
        # Should return None since no outgoing messages
        assert me is None


class TestIMessageProcessorExtraction:
    """Tests for message extraction."""
    
    def test_extract_yields_conversations_first(self, mock_imessage_export):
        """Test that extract yields conversations before messages."""
        processor = IMessageProcessor()
        
        records = list(processor.extract(mock_imessage_export))
        
        # First record should be a conversation
        assert len(records) > 0
        assert isinstance(records[0], NormalizedConversation)
    
    def test_extract_yields_messages(self, mock_imessage_export):
        """Test that extract yields messages."""
        processor = IMessageProcessor()
        
        records = list(processor.extract(mock_imessage_export))
        
        # Should have at least one message
        messages = [r for r in records if isinstance(r, NormalizedMessage)]
        assert len(messages) >= 1
    
    def test_extract_message_has_correct_platform(self, mock_imessage_export):
        """Test that extracted messages have correct platform."""
        processor = IMessageProcessor()
        
        records = list(processor.extract(mock_imessage_export))
        messages = [r for r in records if isinstance(r, NormalizedMessage)]
        
        for msg in messages:
            assert msg.platform == Platform.IMESSAGE
    
    def test_extract_message_has_content(self, mock_imessage_export):
        """Test that extracted messages have text content."""
        processor = IMessageProcessor()
        
        records = list(processor.extract(mock_imessage_export))
        messages = [r for r in records if isinstance(r, NormalizedMessage)]
        
        assert any(m.text == "Test message" for m in messages)
    
    def test_extract_handles_empty_database(self, tmp_path):
        """Test that extract handles empty database gracefully."""
        db_path = tmp_path / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
        """)
        conn.close()
        
        processor = IMessageProcessor()
        
        records = list(processor.extract(tmp_path))
        
        assert records == []


class TestIMessageTimestampParsing:
    """Tests for Apple timestamp parsing."""
    
    def test_parse_timestamp_converts_apple_time(self):
        """Test that Apple timestamps are correctly converted."""
        processor = IMessageProcessor()
        
        # Apple timestamp for 2024-01-15 12:00:00 UTC
        # Nanoseconds since 2001-01-01 00:00:00 UTC
        apple_ns = 726667200000000000  # Approx
        
        result = processor._parse_timestamp(apple_ns)
        
        assert result.year >= 2024
        assert result.tzinfo == timezone.utc
    
    def test_parse_timestamp_handles_zero(self):
        """Test that a missing date does not pose as the newest message."""
        processor = IMessageProcessor()
        
        result = processor._parse_timestamp(0)
        
        assert result == datetime(2001, 1, 1, tzinfo=timezone.utc)
    
    def test_parse_timestamp_handles_none(self):
        """Test that a missing date does not pose as the newest message."""
        processor = IMessageProcessor()
        
        result = processor._parse_timestamp(None)
        
        assert result == datetime(2001, 1, 1, tzinfo=timezone.utc)


class TestIMessageMessageTypeDetection:
    """Tests for message type detection."""
    
    def test_detect_reaction_type(self):
        """Test detection of reaction messages."""
        processor = IMessageProcessor()
        
        # Mock row with reaction code
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 2000,  # Heart reaction
            'item_type': 0,
            'balloon_bundle_id': None,
            'is_audio_message': 0,
            'cache_has_attachments': 0,
            'message_summary_info': None,
            'text': None,
            'attributedBody': None,
        }.get(key)
        
        msg_type, system_action = processor._determine_message_type(row)
        
        assert msg_type == MessageType.REACTION
        assert system_action is None
    
    def test_detect_system_message_type(self):
        """Test detection of system messages."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 0,
            'item_type': 2,  # Name changed
            'group_action_type': 0,
            'balloon_bundle_id': None,
            'is_audio_message': 0,
            'cache_has_attachments': 0,
            'message_summary_info': None,
            'text': None,
            'attributedBody': None,
        }.get(key)
        
        msg_type, system_action = processor._determine_message_type(row)
        
        assert msg_type == MessageType.SYSTEM
        assert system_action == SystemAction.NAME_CHANGED
    
    def test_detect_media_type(self):
        """Test detection of media messages."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 0,
            'item_type': 0,
            'balloon_bundle_id': None,
            'is_audio_message': 0,
            'cache_has_attachments': 1,
            'message_summary_info': None,
            'text': None,
            'attributedBody': None,
        }.get(key)
        
        msg_type, system_action = processor._determine_message_type(row)
        
        assert msg_type == MessageType.MEDIA
    
    def test_detect_audio_type(self):
        """Test detection of audio messages."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 0,
            'item_type': 0,
            'balloon_bundle_id': None,
            'is_audio_message': 1,
            'cache_has_attachments': 0,
            'message_summary_info': None,
            'text': None,
            'attributedBody': None,
        }.get(key)
        
        msg_type, system_action = processor._determine_message_type(row)
        
        assert msg_type == MessageType.AUDIO
    
    def test_detect_text_type(self):
        """Test detection of plain text messages."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 0,
            'item_type': 0,
            'balloon_bundle_id': None,
            'is_audio_message': 0,
            'cache_has_attachments': 0,
            'message_summary_info': None,
            'text': 'Hello world',
            'attributedBody': None,
        }.get(key)
        
        msg_type, system_action = processor._determine_message_type(row)
        
        assert msg_type == MessageType.TEXT
    
    def test_detect_unsent_message_type(self):
        """Test detection of unsent (Undo Send) messages."""
        import plistlib
        processor = IMessageProcessor()
        
        # Create plist with ust=True flag
        unsent_plist = plistlib.dumps({'ust': True, 'otr': {'0': {'lo': 0, 'le': 8}}})
        
        # Unsent message: ust=True AND no content (no text, no attributedBody, no attachments)
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 0,
            'item_type': 0,
            'balloon_bundle_id': None,
            'is_audio_message': 0,
            'cache_has_attachments': 0,
            'message_summary_info': unsent_plist,
            'text': None,
            'attributedBody': None,
        }.get(key)
        
        msg_type, system_action = processor._determine_message_type(row)
        
        assert msg_type == MessageType.SYSTEM
        assert system_action == SystemAction.MESSAGE_UNSENT
    
    def test_message_with_ust_but_content_is_not_unsent(self):
        """Test that messages with ust=True but actual content are not classified as unsent."""
        import plistlib
        processor = IMessageProcessor()
        
        # Create plist with ust=True flag
        unsent_plist = plistlib.dumps({'ust': True, 'otr': {'0': {'lo': 0, 'le': 8}}})
        
        # Message with ust=True but has text content - should NOT be classified as unsent
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 0,
            'item_type': 0,
            'balloon_bundle_id': None,
            'is_audio_message': 0,
            'cache_has_attachments': 0,
            'message_summary_info': unsent_plist,
            'text': 'Hello, this is a real message!',
            'attributedBody': None,
        }.get(key)
        
        msg_type, system_action = processor._determine_message_type(row)
        
        # Should be classified as TEXT, not SYSTEM
        assert msg_type == MessageType.TEXT
        assert system_action is None


class TestIMessageReactionParsing:
    """Tests for reaction type parsing."""
    
    def test_parse_heart_reaction(self):
        """Test parsing heart reaction."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 2000,
            'associated_message_emoji': None,
        }.get(key)
        
        result = processor._parse_reaction_type(row, has_emoji=False)
        
        assert result == "love"
    
    def test_parse_laugh_reaction(self):
        """Test parsing laugh reaction."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 2003,
            'associated_message_emoji': None,
        }.get(key)
        
        result = processor._parse_reaction_type(row, has_emoji=False)
        
        assert result == "laugh"
    
    def test_parse_remove_reaction(self):
        """Test parsing reaction removal."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 3000,  # Remove heart
            'associated_message_emoji': None,
        }.get(key)
        
        result = processor._parse_reaction_type(row, has_emoji=False)
        
        assert result == "remove_love"
    
    def test_parse_custom_emoji_reaction(self):
        """Test parsing custom emoji reaction."""
        processor = IMessageProcessor()
        
        row = MagicMock()
        row.__getitem__ = lambda self, key: {
            'associated_message_type': 2006,
            'associated_message_emoji': "\U0001F44D",  # Thumbs up
        }.get(key)
        
        result = processor._parse_reaction_type(row, has_emoji=True)
        
        assert result == "emoji:\U0001F44D"


class TestIMessageReactionTargetParsing:
    """Tests for reaction target ID parsing."""
    
    def test_parse_simple_guid(self):
        """Test parsing simple GUID target."""
        processor = IMessageProcessor()
        
        result = processor._parse_reaction_target("ABC123-GUID")
        
        assert result == "ABC123-GUID"
    
    def test_parse_prefixed_guid(self):
        """Test parsing prefixed GUID (p:0/GUID)."""
        processor = IMessageProcessor()
        
        result = processor._parse_reaction_target("p:0/ABC123-GUID")
        
        assert result == "ABC123-GUID"
    
    def test_parse_bp_prefixed_guid(self):
        """Test parsing bp: prefixed GUID."""
        processor = IMessageProcessor()
        
        result = processor._parse_reaction_target("bp:ABC123-GUID")
        
        assert result == "ABC123-GUID"
    
    def test_parse_none_returns_none(self):
        """Test that None input returns None."""
        processor = IMessageProcessor()
        
        result = processor._parse_reaction_target(None)
        
        assert result is None


class TestIMessageAttachmentPathResolution:
    """Tests for attachment path resolution."""
    
    def test_resolve_mac_attachment_path(self, tmp_path):
        """Test resolving Mac attachment path."""
        processor = IMessageProcessor()
        
        # Create expected directory structure
        attachments_dir = tmp_path / "Attachments"
        attachments_dir.mkdir()
        (attachments_dir / "test.jpg").touch()
        
        result = processor._resolve_attachment_path(
            "~/Library/Messages/Attachments/test.jpg",
            tmp_path,
            is_iphone=False,
        )
        
        assert result == tmp_path / "Attachments" / "test.jpg"
    
    def test_resolve_iphone_attachment_path(self, tmp_path):
        """Test resolving iPhone attachment path."""
        processor = IMessageProcessor()
        
        attachments_dir = tmp_path / "Attachments"
        attachments_dir.mkdir()
        
        result = processor._resolve_attachment_path(
            "~/Library/SMS/Attachments/test.jpg",
            tmp_path,
            is_iphone=True,
        )
        
        assert result == tmp_path / "Attachments" / "test.jpg"

    def test_name_on_disk_in_another_letter_case(self, tmp_path):
        """Macs ignore letter case, so the database can have another one."""
        (tmp_path / "Attachments").mkdir()
        (tmp_path / "Attachments/IMG_1.MOV").touch()

        result = IMessageProcessor()._resolve_attachment_path(
            "~/Library/Messages/Attachments/IMG_1.mov", tmp_path, is_iphone=False
        )

        assert str(result) == str(tmp_path / "Attachments/IMG_1.MOV")


class TestIMessageConversationExtraction:
    """Tests for conversation extraction."""
    
    def test_conversation_has_correct_platform(self, mock_imessage_export):
        """Test that conversations have correct platform."""
        processor = IMessageProcessor()
        
        records = list(processor.extract(mock_imessage_export))
        conversations = [r for r in records if isinstance(r, NormalizedConversation)]
        
        for conv in conversations:
            assert conv.platform == Platform.IMESSAGE
    
    def test_group_conversation_has_is_group_true(self, tmp_path):
        """Test that group conversations have is_group=True."""
        # Create DB with group chat
        db_path = tmp_path / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+15551234567'), (2, '+15559876543');
            INSERT INTO chat VALUES (1, 'group-guid', 'Family Group', 43, 'chat123');
            INSERT INTO chat_handle_join VALUES (1, 1), (1, 2);
            -- Need at least one message for the conversation to be returned
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-1', 'Hello group!', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (1, 1);
        """)
        conn.close()
        
        processor = IMessageProcessor()
        
        records = list(processor.extract(tmp_path))
        conversations = [r for r in records if isinstance(r, NormalizedConversation)]
        
        assert len(conversations) == 1
        assert conversations[0].is_group is True
        assert conversations[0].name == "Family Group"


class TestIMessageChatIdentifierAsPlatformId:
    """Tests for using chat_identifier instead of ROWID as platform_id.
    
    This prevents conversation collisions when importing multiple iMessage exports,
    where different exports can have different conversations at the same ROWID.
    """
    
    def test_conversation_uses_chat_identifier_as_platform_id(self, tmp_path):
        """Test that conversations use chat_identifier as platform_id, not ROWID."""
        db_path = tmp_path / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+14045550265');
            -- ROWID is 945, but chat_identifier is +14045550265
            INSERT INTO chat VALUES (945, 'chat-guid-1', NULL, 45, '+14045550265');
            INSERT INTO chat_handle_join VALUES (945, 1);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-1', 'Hello!', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (945, 1);
        """)
        conn.close()
        
        processor = IMessageProcessor()
        records = list(processor.extract(tmp_path))
        conversations = [r for r in records if isinstance(r, NormalizedConversation)]
        
        assert len(conversations) == 1
        # platform_id should be chat_identifier, not ROWID "945"
        assert conversations[0].platform_id == '+14045550265'
    
    def test_message_references_conversation_by_chat_identifier(self, tmp_path):
        """Test that messages use chat_identifier for conversation_id."""
        db_path = tmp_path / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+15551234567');
            -- ROWID is 100, chat_identifier is the phone number
            INSERT INTO chat VALUES (100, 'chat-guid-dm', NULL, 45, '+15551234567');
            INSERT INTO chat_handle_join VALUES (100, 1);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-1', 'Test message', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (100, 1);
        """)
        conn.close()
        
        processor = IMessageProcessor()
        records = list(processor.extract(tmp_path))
        messages = [r for r in records if isinstance(r, NormalizedMessage)]
        
        assert len(messages) == 1
        # conversation_id should be chat_identifier, not ROWID "100"
        assert messages[0].conversation_id == '+15551234567'
    
    def test_group_chat_uses_chat_identifier(self, tmp_path):
        """Test that group chat conversations use chat_identifier as platform_id."""
        db_path = tmp_path / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+15551234567'), (2, '+15559876543');
            -- ROWID is 1, but chat_identifier is a group hash
            INSERT INTO chat VALUES (1, 'group-guid', 'Family Group', 43, 'chat100000000000000002');
            INSERT INTO chat_handle_join VALUES (1, 1), (1, 2);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-1', 'Hello group!', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (1, 1);
        """)
        conn.close()
        
        processor = IMessageProcessor()
        records = list(processor.extract(tmp_path))
        conversations = [r for r in records if isinstance(r, NormalizedConversation)]
        messages = [r for r in records if isinstance(r, NormalizedMessage)]
        
        assert len(conversations) == 1
        # platform_id should be the group chat_identifier, not ROWID "1"
        assert conversations[0].platform_id == 'chat100000000000000002'
        
        assert len(messages) == 1
        # Message should reference the same chat_identifier
        assert messages[0].conversation_id == 'chat100000000000000002'
    
    def test_skips_conversation_with_null_chat_identifier(self, tmp_path):
        """Test that conversations with NULL chat_identifier are skipped."""
        db_path = tmp_path / "chat.db"
        conn = sqlite3.connect(db_path)
        conn.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+15551234567');
            -- Valid conversation with chat_identifier
            INSERT INTO chat VALUES (1, 'chat-guid-1', NULL, 45, '+15551234567');
            -- Invalid conversation with NULL chat_identifier
            INSERT INTO chat VALUES (2, 'chat-guid-2', NULL, 45, NULL);
            INSERT INTO chat_handle_join VALUES (1, 1), (2, 1);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-1', 'Valid message', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (2, 'msg-guid-2', 'Message in null chat', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (1, 1), (2, 2);
        """)
        conn.close()
        
        processor = IMessageProcessor()
        records = list(processor.extract(tmp_path))
        conversations = [r for r in records if isinstance(r, NormalizedConversation)]
        messages = [r for r in records if isinstance(r, NormalizedMessage)]
        
        # Only the valid conversation should be returned
        assert len(conversations) == 1
        assert conversations[0].platform_id == '+15551234567'
        
        # Only the message from the valid conversation should be returned
        assert len(messages) == 1
        assert messages[0].text == 'Valid message'
    
    def test_different_rowids_same_chat_identifier_use_same_platform_id(self, tmp_path):
        """Test that even with different ROWIDs, same chat_identifier produces same platform_id.
        
        This simulates what would happen if the same conversation appeared in two different
        exports with different ROWIDs - they should be identified as the same conversation.
        """
        # Create export 1: ROWID 1, chat_identifier +15551234567
        export1 = tmp_path / "export1"
        export1.mkdir()
        db_path1 = export1 / "chat.db"
        conn1 = sqlite3.connect(db_path1)
        conn1.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+15551234567');
            INSERT INTO chat VALUES (1, 'chat-guid-1', NULL, 45, '+15551234567');
            INSERT INTO chat_handle_join VALUES (1, 1);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-1', 'Message from export 1', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (1, 1);
        """)
        conn1.close()
        
        # Create export 2: ROWID 999 (different!), same chat_identifier +15551234567
        export2 = tmp_path / "export2"
        export2.mkdir()
        db_path2 = export2 / "chat.db"
        conn2 = sqlite3.connect(db_path2)
        conn2.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+15551234567');
            INSERT INTO chat VALUES (999, 'chat-guid-2', NULL, 45, '+15551234567');
            INSERT INTO chat_handle_join VALUES (999, 1);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-2', 'Message from export 2', 696000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (999, 1);
        """)
        conn2.close()
        
        processor = IMessageProcessor()
        
        # Extract from both exports
        records1 = list(processor.extract(export1))
        records2 = list(processor.extract(export2))
        
        conversations1 = [r for r in records1 if isinstance(r, NormalizedConversation)]
        conversations2 = [r for r in records2 if isinstance(r, NormalizedConversation)]
        
        # Both should have the same platform_id despite different ROWIDs
        assert conversations1[0].platform_id == '+15551234567'
        assert conversations2[0].platform_id == '+15551234567'
        assert conversations1[0].platform_id == conversations2[0].platform_id
    
    def test_same_rowid_different_chat_identifier_use_different_platform_ids(self, tmp_path):
        """Test that same ROWIDs with different chat_identifiers produce different platform_ids.
        
        This is the core bug fix - previously these would collide because ROWID was used.
        """
        # Create export 1: ROWID 945, chat_identifier 59249 (short code)
        export1 = tmp_path / "export1"
        export1.mkdir()
        db_path1 = export1 / "chat.db"
        conn1 = sqlite3.connect(db_path1)
        conn1.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '59249');
            INSERT INTO chat VALUES (945, 'chat-guid-1', NULL, 45, '59249');
            INSERT INTO chat_handle_join VALUES (945, 1);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-1', 'Short code message', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'SMS', 0);
            INSERT INTO chat_message_join VALUES (945, 1);
        """)
        conn1.close()
        
        # Create export 2: SAME ROWID 945, but different chat_identifier +14045550265
        export2 = tmp_path / "export2"
        export2.mkdir()
        db_path2 = export2 / "chat.db"
        conn2 = sqlite3.connect(db_path2)
        conn2.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, display_name TEXT, style INTEGER, chat_identifier TEXT);
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INTEGER,
                date_edited INTEGER, is_from_me INTEGER, handle_id INTEGER,
                cache_has_attachments INTEGER, associated_message_type INTEGER,
                associated_message_guid TEXT, associated_message_emoji TEXT,
                balloon_bundle_id TEXT, item_type INTEGER,
                is_audio_message INTEGER, service TEXT,
                is_empty INTEGER DEFAULT 0,
                attributedBody BLOB,
                message_summary_info BLOB,
                other_handle INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, is_sticker INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            
            INSERT INTO handle VALUES (1, '+14045550265');
            INSERT INTO chat VALUES (945, 'chat-guid-2', NULL, 45, '+14045550265');
            INSERT INTO chat_handle_join VALUES (945, 1);
            INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
            VALUES (1, 'msg-guid-2', 'Real person message', 696000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
            INSERT INTO chat_message_join VALUES (945, 1);
        """)
        conn2.close()
        
        processor = IMessageProcessor()
        
        # Extract from both exports
        records1 = list(processor.extract(export1))
        records2 = list(processor.extract(export2))
        
        conversations1 = [r for r in records1 if isinstance(r, NormalizedConversation)]
        conversations2 = [r for r in records2 if isinstance(r, NormalizedConversation)]
        messages1 = [r for r in records1 if isinstance(r, NormalizedMessage)]
        messages2 = [r for r in records2 if isinstance(r, NormalizedMessage)]
        
        # Despite same ROWID 945, they should have DIFFERENT platform_ids
        assert conversations1[0].platform_id == '59249'
        assert conversations2[0].platform_id == '+14045550265'
        assert conversations1[0].platform_id != conversations2[0].platform_id
        
        # Messages should also reference the correct conversation_id
        assert messages1[0].conversation_id == '59249'
        assert messages2[0].conversation_id == '+14045550265'
        assert messages1[0].conversation_id != messages2[0].conversation_id

