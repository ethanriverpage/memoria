"""Unit tests for base processor interface and utilities."""

import pytest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

from viewer.processors.base import BaseProcessor, Processor
from viewer.processors.types import MeIdentity


class TestProcessorProtocol:
    """Tests for Processor protocol compliance."""
    
    def test_processor_protocol_defines_required_methods(self):
        """Test that Processor protocol defines all required methods."""
        # Create a mock that implements the protocol
        mock = MagicMock(spec=Processor)
        
        # Verify protocol methods exist
        assert hasattr(mock, 'platform_name')
        assert hasattr(mock, 'detect')
        assert hasattr(mock, 'extract')
        assert hasattr(mock, 'get_me_identity')
        assert hasattr(mock, 'estimate_count')
    
    def test_processor_is_runtime_checkable(self):
        """Test that Processor protocol is runtime checkable."""
        class ValidProcessor:
            @property
            def platform_name(self) -> str:
                return "test"
            
            def detect(self, path: Path) -> tuple[bool, float]:
                return True, 1.0
            
            def extract(self, path: Path):
                yield from []
            
            def get_me_identity(self, path: Path):
                return None
            
            def estimate_count(self, path: Path) -> int:
                return 0
        
        proc = ValidProcessor()
        assert isinstance(proc, Processor)


class TestBaseProcessor:
    """Tests for BaseProcessor abstract class."""
    
    def test_base_processor_is_abstract(self):
        """Test that BaseProcessor cannot be instantiated directly."""
        with pytest.raises(TypeError):
            BaseProcessor()
    
    def test_normalize_phone_formats_e164(self):
        """Test phone number normalization to E.164 format."""
        # Create a concrete subclass for testing
        class TestProcessor(BaseProcessor):
            @property
            def platform_name(self):
                return "test"
            
            def detect(self, path):
                return False, 0.0
            
            def extract(self, path):
                yield from []
            
            def get_me_identity(self, path):
                return None
            
            def estimate_count(self, path):
                return 0
        
        proc = TestProcessor()
        
        # Test various phone formats
        assert proc._normalize_phone("(404) 555-1234") == "+14045551234"
        assert proc._normalize_phone("404-555-1234") == "+14045551234"
        assert proc._normalize_phone("4045551234") == "+14045551234"
        assert proc._normalize_phone("+1 404 555 1234") == "+14045551234"
        assert proc._normalize_phone("14045551234") == "+14045551234"
    
    def test_normalize_phone_preserves_existing_plus(self):
        """Test that existing + prefix is preserved."""
        class TestProcessor(BaseProcessor):
            @property
            def platform_name(self):
                return "test"
            
            def detect(self, path):
                return False, 0.0
            
            def extract(self, path):
                yield from []
            
            def get_me_identity(self, path):
                return None
            
            def estimate_count(self, path):
                return 0
        
        proc = TestProcessor()
        
        assert proc._normalize_phone("+14045551234") == "+14045551234"
        assert proc._normalize_phone("+442071234567") == "+442071234567"
    
    def test_normalize_email_lowercases(self):
        """Test email normalization to lowercase with Gmail handling."""
        class TestProcessor(BaseProcessor):
            @property
            def platform_name(self):
                return "test"
            
            def detect(self, path):
                return False, 0.0
            
            def extract(self, path):
                yield from []
            
            def get_me_identity(self, path):
                return None
            
            def estimate_count(self, path):
                return 0
        
        proc = TestProcessor()
        
        # Gmail addresses: dots are removed (Gmail ignores dots in local part)
        assert proc._normalize_email("Test.User@Gmail.Com") == "testuser@gmail.com"
        # Non-Gmail addresses: dots are preserved
        assert proc._normalize_email("Test.User@Example.Com") == "test.user@example.com"
        # Whitespace is trimmed
        assert proc._normalize_email("  user@example.com  ") == "user@example.com"
    
    def test_normalize_username_strips_at(self):
        """Test username normalization strips @ prefix."""
        class TestProcessor(BaseProcessor):
            @property
            def platform_name(self):
                return "test"
            
            def detect(self, path):
                return False, 0.0
            
            def extract(self, path):
                yield from []
            
            def get_me_identity(self, path):
                return None
            
            def estimate_count(self, path):
                return 0
        
        proc = TestProcessor()
        
        assert proc._normalize_username("@testuser") == "testuser"
        assert proc._normalize_username("TestUser") == "testuser"
        assert proc._normalize_username("  @USER  ") == "user"


class TestNormalizedMessageCanonicalId:
    """Tests for NormalizedMessage.generate_canonical_id method."""
    
    def test_imessage_canonical_id_format(self, message_factory):
        """Test iMessage canonical ID format."""
        msg = message_factory.create(
            platform="imessage",
            platform_id="ABC123-GUID",
        )
        
        canonical_id = msg.generate_canonical_id()
        
        assert canonical_id == "imessage:ABC123-GUID"
    
    def test_imessage_edit_canonical_id_format(self, message_factory):
        """Test iMessage edit version canonical ID format."""
        msg = message_factory.create(
            platform="imessage",
            platform_id="ABC123-GUID",
            raw_metadata={"edit_version": 2},
        )
        
        canonical_id = msg.generate_canonical_id()
        
        assert canonical_id == "imessage:ABC123-GUID:v2"
    
    def test_google_chat_canonical_id_format(self, message_factory):
        """Test Google Chat canonical ID format."""
        msg = message_factory.create(
            platform="google_chat",
            platform_id="msg-id-123",
        )
        
        canonical_id = msg.generate_canonical_id()
        
        assert canonical_id == "google_chat:msg-id-123"
    
    def test_snapchat_canonical_id_includes_content_hash(self, message_factory):
        """Test Snapchat canonical ID includes content hash."""
        msg = message_factory.create(
            platform="snapchat",
            conversation_id="conv-123",
            sender="friend_user",
            text="Hello from Snapchat!",
        )
        
        canonical_id = msg.generate_canonical_id()
        
        # Should include platform, conversation, timestamp, sender, and content hash
        assert canonical_id.startswith("snapchat:")
        assert "conv-123" in canonical_id
        assert "friend_user" in canonical_id
    
    def test_instagram_canonical_id_includes_content_hash(self, message_factory):
        """Test Instagram canonical ID includes content hash."""
        msg = message_factory.create(
            platform="instagram",
            conversation_id="conv-456",
            sender="instagram_user",
            text="Hello from Instagram!",
        )
        
        canonical_id = msg.generate_canonical_id()
        
        assert canonical_id.startswith("instagram:")
        assert "conv-456" in canonical_id
        # Names change between exports, so the ID leaves the sender out
        assert "instagram_user" not in canonical_id
    
    @pytest.mark.parametrize("platform, message_type, expected", [
        ("imessage", "text", "imessage:guid-1:v2"),
        ("google_chat", "text", "google_chat:guid-1"),
        (
            "snapchat",
            "text",
            "snapchat:friend_12345678901:1651399200000000:pat:185f8db32271",
        ),
        (
            "snapchat",
            "media",
            "snapchat:friend_12345678901:1651399200000000:pat:185f8db32271",
        ),
    ])
    def test_ids_of_other_platforms_never_change(
        self, message_factory, platform, message_type, expected
    ):
        """Databases have these IDs, so another form would add messages again."""
        msg = message_factory.create(
            platform=platform,
            platform_id="guid-1",
            conversation_id="friend_12345678901",
            sender="pat",
            text="Hello",
            timestamp=datetime(2022, 5, 1, 10, 0, tzinfo=timezone.utc),
            message_type=message_type,
            raw_metadata={"edit_version": 2},
        )
        assert msg.generate_canonical_id() == expected

    def test_canonical_id_consistent_for_same_message(self, message_factory, fixed_time):
        """Test that canonical ID is consistent for the same message data."""
        msg1 = message_factory.create(
            platform="instagram",
            conversation_id="conv-1",
            sender="user",
            text="Same content",
            timestamp=fixed_time,
        )
        
        msg2 = message_factory.create(
            platform="instagram",
            conversation_id="conv-1",
            sender="user",
            text="Same content",
            timestamp=fixed_time,
        )
        
        assert msg1.generate_canonical_id() == msg2.generate_canonical_id()
    
    def test_canonical_id_differs_for_different_content(self, message_factory, fixed_time):
        """Test that different content produces different canonical IDs."""
        msg1 = message_factory.create(
            platform="snapchat",
            conversation_id="conv-1",
            sender="user",
            text="Content A",
            timestamp=fixed_time,
        )
        
        msg2 = message_factory.create(
            platform="snapchat",
            conversation_id="conv-1",
            sender="user",
            text="Content B",
            timestamp=fixed_time,
        )
        
        assert msg1.generate_canonical_id() != msg2.generate_canonical_id()


class TestMeIdentity:
    """Tests for MeIdentity dataclass."""
    
    def test_me_identity_basic_fields(self):
        """Test MeIdentity with basic fields."""
        from viewer.db.enums import Platform
        
        me = MeIdentity(
            platform=Platform.IMESSAGE,
            identifier="+15551234567",
        )
        
        assert me.platform == Platform.IMESSAGE
        assert me.identifier == "+15551234567"
        assert me.display_name is None
        assert me.account_id is None
    
    def test_me_identity_with_optional_fields(self):
        """Test MeIdentity with optional fields."""
        from viewer.db.enums import Platform
        
        me = MeIdentity(
            platform=Platform.INSTAGRAM,
            identifier="myusername",
            display_name="My Name",
            account_id="account-123",
        )
        
        assert me.display_name == "My Name"
        assert me.account_id == "account-123"


class TestAttachmentRef:
    """Tests for AttachmentRef dataclass."""
    
    def test_attachment_ref_exists_true(self, tmp_path):
        """Test AttachmentRef.exists returns True for existing files."""
        from viewer.processors.types import AttachmentRef
        
        # Create a test file
        test_file = tmp_path / "test_image.jpg"
        test_file.write_text("fake image data")
        
        ref = AttachmentRef(
            source_path=test_file,
            original_filename="test_image.jpg",
            mime_type="image/jpeg",
        )
        
        assert ref.exists() is True
    
    def test_attachment_ref_exists_false(self, tmp_path):
        """Test AttachmentRef.exists returns False for missing files."""
        from viewer.processors.types import AttachmentRef
        
        ref = AttachmentRef(
            source_path=tmp_path / "nonexistent.jpg",
            original_filename="nonexistent.jpg",
        )
        
        assert ref.exists() is False

