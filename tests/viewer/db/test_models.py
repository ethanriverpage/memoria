"""Tests for database Pydantic models."""

from datetime import datetime, timezone

from viewer.db.models import (
    Contact,
    ContactIdentity,
    Conversation,
    Message,
    Attachment,
    ImportLog,
    PlatformStats,
    TimelineStats,
    Stats,
)
from viewer.db.enums import Platform, IdentityType, MessageType, ImportStatus


class TestContactModel:
    """Tests for Contact model."""
    
    def test_contact_has_default_id(self):
        """Test that Contact generates an ID by default."""
        contact = Contact()
        assert contact.id is not None
        assert len(contact.id) > 0
    
    def test_contact_has_default_timestamps(self):
        """Test that Contact has default timestamps."""
        contact = Contact()
        assert contact.created_at is not None
        assert contact.updated_at is not None
    
    def test_contact_optional_fields(self):
        """Test that optional fields default to None/False."""
        contact = Contact()
        assert contact.display_name is None
        assert contact.is_me is False
        assert contact.has_photo is False
    
    def test_contact_with_display_name(self):
        """Test Contact with display name."""
        contact = Contact(display_name="John Doe")
        assert contact.display_name == "John Doe"


class TestContactIdentityModel:
    """Tests for ContactIdentity model."""
    
    def test_contact_identity_requires_fields(self):
        """Test that ContactIdentity requires platform and identity fields."""
        identity = ContactIdentity(
            contact_id="contact-123",
            platform=Platform.IMESSAGE,
            identity_type=IdentityType.PHONE,
            identity_value="+14045551234",
        )
        assert identity.contact_id == "contact-123"
        assert identity.platform == Platform.IMESSAGE
        assert identity.identity_type == IdentityType.PHONE
        assert identity.identity_value == "+14045551234"
    
    def test_contact_identity_optional_display_name(self):
        """Test ContactIdentity optional display name."""
        identity = ContactIdentity(
            contact_id="contact-123",
            platform=Platform.INSTAGRAM,
            identity_type=IdentityType.USERNAME,
            identity_value="@johndoe",
            display_name="John Doe",
        )
        assert identity.display_name == "John Doe"


class TestConversationModel:
    """Tests for Conversation model."""
    
    def test_conversation_requires_platform(self):
        """Test that Conversation requires platform field."""
        conv = Conversation(platform=Platform.IMESSAGE)
        assert conv.platform == Platform.IMESSAGE
        assert conv.id is not None
    
    def test_conversation_defaults(self):
        """Test Conversation default values."""
        conv = Conversation(platform=Platform.INSTAGRAM)
        assert conv.is_group is False
        assert conv.message_count == 0
        assert conv.name is None
        assert conv.contact_id is None
    
    def test_conversation_group_chat(self):
        """Test Conversation as group chat."""
        conv = Conversation(
            platform=Platform.GOOGLE_CHAT,
            name="Team Chat",
            is_group=True,
        )
        assert conv.is_group is True
        assert conv.name == "Team Chat"


class TestMessageModel:
    """Tests for Message model."""
    
    def test_message_requires_id_and_platform(self):
        """Test that Message requires id, platform, and other fields."""
        msg = Message(
            id="msg-123",
            platform=Platform.IMESSAGE,
            conversation_id="conv-456",
            timestamp=datetime.now(timezone.utc),
            message_type=MessageType.TEXT,
        )
        assert msg.id == "msg-123"
        assert msg.platform == Platform.IMESSAGE
        assert msg.message_type == MessageType.TEXT
    
    def test_message_with_text(self):
        """Test Message with text content."""
        msg = Message(
            id="msg-123",
            platform=Platform.INSTAGRAM,
            conversation_id="conv-456",
            timestamp=datetime.now(timezone.utc),
            message_type=MessageType.TEXT,
            text="Hello world!",
        )
        assert msg.text == "Hello world!"
    
    def test_message_reaction(self):
        """Test Message as reaction."""
        msg = Message(
            id="msg-reaction",
            platform=Platform.IMESSAGE,
            conversation_id="conv-456",
            timestamp=datetime.now(timezone.utc),
            message_type=MessageType.REACTION,
            reaction_type="Loved",
            reaction_target_id="msg-original",
        )
        assert msg.message_type == MessageType.REACTION
        assert msg.reaction_type == "Loved"


class TestAttachmentModel:
    """Tests for Attachment model."""
    
    def test_attachment_requires_message_id(self):
        """Test that Attachment requires message_id."""
        attachment = Attachment(message_id="msg-123")
        assert attachment.message_id == "msg-123"
        assert attachment.id is not None
    
    def test_attachment_with_media_info(self):
        """Test Attachment with media metadata."""
        attachment = Attachment(
            message_id="msg-123",
            mime_type="image/jpeg",
            width=1920,
            height=1080,
            size_bytes=1024000,
        )
        assert attachment.mime_type == "image/jpeg"
        assert attachment.width == 1920


class TestImportLogModel:
    """Tests for ImportLog model."""
    
    def test_import_log_defaults(self):
        """Test ImportLog default values."""
        log = ImportLog()
        assert log.id is not None
        assert log.status == ImportStatus.PENDING
        assert log.messages_added == 0
        assert log.messages_skipped == 0
    
    def test_import_log_with_stats(self):
        """Test ImportLog with import stats."""
        log = ImportLog(
            status=ImportStatus.COMPLETED,
            messages_added=1000,
            messages_skipped=50,
            contacts_created=25,
        )
        assert log.status == ImportStatus.COMPLETED
        assert log.messages_added == 1000


class TestStatsModels:
    """Tests for stats models."""
    
    def test_platform_stats(self):
        """Test PlatformStats model."""
        stats = PlatformStats(messages=100, contacts=10, conversations=5)
        assert stats.messages == 100
        assert stats.contacts == 10
        assert stats.conversations == 5
    
    def test_timeline_stats(self):
        """Test TimelineStats model."""
        now = datetime.now(timezone.utc)
        stats = TimelineStats(
            first_message=now,
            last_message=now,
            by_year={"2024": 500, "2023": 300},
        )
        assert stats.first_message == now
        assert stats.by_year["2024"] == 500
    
    def test_stats_aggregate(self):
        """Test Stats aggregate model."""
        stats = Stats(
            total_messages=1000,
            total_contacts=50,
            total_conversations=25,
            by_platform={
                "imessage": PlatformStats(messages=600, contacts=30, conversations=15),
                "instagram": PlatformStats(messages=400, contacts=20, conversations=10),
            },
            timeline=TimelineStats(),
        )
        assert stats.total_messages == 1000
        assert stats.by_platform["imessage"].messages == 600
