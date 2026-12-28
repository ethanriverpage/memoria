"""
Pytest configuration and shared fixtures for the test suite.

This module provides:
- Database fixtures (in-memory and test file databases)
- Mock data factories for consistent test data
- Platform processor fixtures
"""

import os
import pytest
import sqlite3
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Generator, Optional
from unittest.mock import MagicMock
from uuid import uuid4

# Set test environment before imports
os.environ["DATABASE_PATH"] = ":memory:"


# =============================================================================
# DATABASE FIXTURES
# =============================================================================

@pytest.fixture
def temp_db() -> Generator[Path, None, None]:
    """Create a temporary database file for tests that need file-based DB."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    
    # Initialize with schema
    from viewer.db.connection import init_database
    init_database(db_path)
    
    yield db_path
    
    # Cleanup
    if db_path.exists():
        db_path.unlink()


@pytest.fixture
def in_memory_db() -> Generator[sqlite3.Connection, None, None]:
    """Create an in-memory SQLite database initialized with schema."""
    import viewer.db.connection as conn_module
    
    # Read schema
    schema_path = Path(__file__).parents[2] / "viewer" / "db" / "schema.sql"
    schema_sql = schema_path.read_text()
    
    # Create in-memory connection
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(schema_sql)
    
    # Patch the module to use this connection
    original_path = conn_module._DATABASE_PATH
    conn_module._DATABASE_PATH = Path(":memory:")
    
    yield conn
    
    # Restore
    conn_module._DATABASE_PATH = original_path
    conn.close()


@pytest.fixture
def mock_db_connection():
    """Provide a mock database connection for unit tests."""
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = None
    mock_conn.execute.return_value.fetchall.return_value = []
    return mock_conn


# =============================================================================
# DATA FACTORIES
# =============================================================================

class MessageFactory:
    """Factory for creating test message data."""
    
    @staticmethod
    def create(
        platform: str = "imessage",
        platform_id: Optional[str] = None,
        conversation_id: str = "conv-1",
        sender: str = "+15551234567",
        text: str = "Hello, world!",
        is_from_me: bool = False,
        timestamp: Optional[datetime] = None,
        message_type: str = "text",
        raw_metadata: Optional[dict] = None,
    ):
        """Create a NormalizedMessage for testing."""
        from viewer.db.enums import Platform, MessageType
        from viewer.processors.types import NormalizedMessage
        
        platform_enum = Platform(platform)
        msg_type_enum = MessageType(message_type)
        
        return NormalizedMessage(
            platform=platform_enum,
            platform_id=platform_id or str(uuid4()),
            conversation_id=conversation_id,
            sender_identifier=sender,
            timestamp=timestamp or datetime.now(timezone.utc),
            message_type=msg_type_enum,
            text=text,
            is_from_me=is_from_me,
            raw_metadata=raw_metadata or {},
        )


class ConversationFactory:
    """Factory for creating test conversation data."""
    
    @staticmethod
    def create(
        platform: str = "imessage",
        platform_id: Optional[str] = None,
        name: Optional[str] = None,
        is_group: bool = False,
        participants: Optional[list] = None,
    ):
        """Create a NormalizedConversation for testing."""
        from viewer.db.enums import Platform
        from viewer.processors.types import NormalizedConversation
        
        return NormalizedConversation(
            platform=Platform(platform),
            platform_id=platform_id or str(uuid4()),
            name=name,
            is_group=is_group,
            participant_identifiers=participants or ["+15551234567"],
        )


class ContactFactory:
    """Factory for creating test contact data."""
    
    @staticmethod
    def create(
        display_name: Optional[str] = None,
        is_me: bool = False,
        message_count: int = 0,
    ):
        """Create a Contact model for testing."""
        from viewer.db.models import Contact
        
        return Contact(
            display_name=display_name,
            is_me=is_me,
            message_count=message_count,
        )
    
    @staticmethod
    def create_identity(
        contact_id: str,
        platform: str = "imessage",
        identity_type: str = "phone",
        identity_value: str = "+15551234567",
        display_name: Optional[str] = None,
    ):
        """Create a ContactIdentity model for testing."""
        from viewer.db.enums import Platform, IdentityType
        from viewer.db.models import ContactIdentity
        
        return ContactIdentity(
            contact_id=contact_id,
            platform=Platform(platform),
            identity_type=IdentityType(identity_type),
            identity_value=identity_value,
            display_name=display_name,
        )


@pytest.fixture
def message_factory():
    """Provide MessageFactory for tests."""
    return MessageFactory


@pytest.fixture
def conversation_factory():
    """Provide ConversationFactory for tests."""
    return ConversationFactory


@pytest.fixture
def contact_factory():
    """Provide ContactFactory for tests."""
    return ContactFactory


# =============================================================================
# TIME FIXTURES
# =============================================================================

@pytest.fixture
def fixed_time():
    """Provide a fixed datetime for deterministic tests."""
    return datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def time_sequence(fixed_time):
    """Generate a sequence of timestamps for message ordering tests."""
    def generate(count: int, interval_minutes: int = 5):
        return [
            fixed_time + timedelta(minutes=i * interval_minutes)
            for i in range(count)
        ]
    return generate


# =============================================================================
# PROCESSOR FIXTURES
# =============================================================================

@pytest.fixture
def mock_imessage_export(tmp_path) -> Path:
    """Create a mock iMessage export structure."""
    export_dir = tmp_path / "imessage-export"
    export_dir.mkdir()
    
    # Create minimal chat.db with all columns the processor expects
    db_path = export_dir / "chat.db"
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
        
        -- Insert test data
        INSERT INTO handle VALUES (1, '+15551234567');
        INSERT INTO chat VALUES (1, 'chat-guid-1', NULL, 45, '+15551234567');
        INSERT INTO chat_handle_join VALUES (1, 1);
        INSERT INTO message (ROWID, guid, text, date, date_edited, is_from_me, handle_id, cache_has_attachments, associated_message_type, associated_message_guid, balloon_bundle_id, item_type, is_audio_message, service, is_empty)
        VALUES (1, 'msg-guid-1', 'Test message', 695000000000000000, 0, 0, 1, 0, 0, NULL, NULL, 0, 0, 'iMessage', 0);
        INSERT INTO chat_message_join VALUES (1, 1);
    """)
    conn.close()
    
    # Create attachments directory
    (export_dir / "Attachments").mkdir()
    
    return export_dir


@pytest.fixture
def mock_instagram_export(tmp_path) -> Path:
    """Create a mock Instagram export structure."""
    export_dir = tmp_path / "instagram-testuser-20240115"
    export_dir.mkdir()
    
    messages_dir = export_dir / "your_instagram_activity" / "messages" / "inbox"
    messages_dir.mkdir(parents=True)
    
    # Create a conversation folder
    conv_dir = messages_dir / "testconversation_12345"
    conv_dir.mkdir()
    
    # Create message file
    import json
    messages_data = {
        "participants": [{"name": "Test User"}, {"name": "Friend"}],
        "messages": [
            {
                "sender_name": "Test User",
                "timestamp_ms": 1705320000000,
                "content": "Hello from Instagram!",
                "type": "Generic"
            }
        ],
        "title": "Test User",
        "is_still_participant": True
    }
    
    (conv_dir / "message_1.json").write_text(json.dumps(messages_data))
    
    return export_dir


@pytest.fixture
def mock_google_chat_export(tmp_path) -> Path:
    """Create a mock Google Chat export structure."""
    export_dir = tmp_path / "google-takeout"
    groups_dir = export_dir / "Google Chat" / "Groups"
    groups_dir.mkdir(parents=True)
    
    # Create DM folder
    dm_dir = groups_dir / "DM Test User"
    dm_dir.mkdir()
    
    import json
    messages_data = {
        "messages": [
            {
                "creator": {"email": "test@gmail.com", "name": "Test User"},
                "created_date": "2024-01-15T12:00:00Z",
                "text": "Hello from Google Chat!",
                "message_id": "msg-123"
            }
        ]
    }
    
    (dm_dir / "messages.json").write_text(json.dumps(messages_data))
    
    # Create user info
    user_info_dir = export_dir / "Google Chat" / "Users"
    user_info_dir.mkdir(parents=True)
    
    user_info = {
        "user": {"email": "test@gmail.com", "name": "Test User"}
    }
    (user_info_dir / "test@gmail.com" / "user_info.json").parent.mkdir(parents=True)
    (user_info_dir / "test@gmail.com" / "user_info.json").write_text(json.dumps(user_info))
    
    return export_dir


@pytest.fixture
def mock_snapchat_export(tmp_path) -> Path:
    """Create a mock Snapchat export structure."""
    export_dir = tmp_path / "snapchat-export"
    json_dir = export_dir / "json"
    json_dir.mkdir(parents=True)
    
    import json
    chat_history = {
        "Received Saved Chat History": [
            {
                "From": "friend_user",
                "Conversation Title": "Friend User",
                "Created": "2024-01-15T12:00:00Z",
                "Text": "Hello from Snapchat!",
                "Media Type": "TEXT"
            }
        ],
        "Sent Saved Chat History": [
            {
                "To": "friend_user",
                "Conversation Title": "Friend User", 
                "Created": "2024-01-15T12:01:00Z",
                "Text": "Reply from me!",
                "Media Type": "TEXT"
            }
        ]
    }
    
    (json_dir / "chat_history.json").write_text(json.dumps(chat_history))
    
    return export_dir


# =============================================================================
# IMPORT/EXPORT FIXTURES
# =============================================================================

@pytest.fixture
def mock_import_root(tmp_path) -> Path:
    """Create a mock import directory structure."""
    import_dir = tmp_path / "import"
    
    # Create platform directories
    (import_dir / "imessage").mkdir(parents=True)
    (import_dir / "instagram").mkdir(parents=True)
    (import_dir / "google").mkdir(parents=True)
    (import_dir / "snapchat").mkdir(parents=True)
    
    return import_dir


@pytest.fixture
def mock_media_root(tmp_path) -> Path:
    """Create a mock media directory."""
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    return media_dir


# =============================================================================
# CLEANUP MARKERS
# =============================================================================

@pytest.fixture(autouse=True)
def reset_singletons():
    """Reset singleton instances between tests."""
    yield
    
    # Reset singletons to avoid test pollution
    import viewer.pipeline.deduplication as dedup_module
    import viewer.contacts.normalizer as norm_module
    
    dedup_module._dedup_engine = None
    norm_module._normalizer = None


# =============================================================================
# TEST MARKERS
# =============================================================================

def pytest_configure(config):
    """Register custom markers."""
    config.addinivalue_line("markers", "slow: marks tests as slow (deselect with '-m \"not slow\"')")
    config.addinivalue_line("markers", "integration: marks tests as integration tests")
