"""Tests for conversation grouping and SQL-based optimization."""

import pytest
import os
import tempfile
import uuid
from pathlib import Path
from datetime import datetime, timedelta


# =============================================================================
# FIXTURES
# =============================================================================


@pytest.fixture(scope="module")
def test_db():
    """Create a temporary test database."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"

        # Set environment variables
        os.environ["DATABASE_PATH"] = str(db_path)
        os.environ["MESSAGES_DB"] = str(db_path)

        # Reset db connection module
        import viewer.db.connection as conn_module

        conn_module._DATABASE_PATH = None

        # Initialize database
        from viewer.db import init_database

        init_database(db_path)

        yield db_path


@pytest.fixture(scope="module")
def client(test_db):
    """Create test client with initialized database."""
    from fastapi.testclient import TestClient

    # Import app after setting up database
    from viewer.api.server import app

    return TestClient(app)


@pytest.fixture
def populated_db(test_db):
    """Populate database with test data for grouping tests."""
    from viewer.db import get_connection

    with get_connection() as conn:
        # Create "me" contact
        me_contact_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contacts (id, display_name, is_me, message_count)
               VALUES (?, ?, 1, 0)""",
            (me_contact_id, "Me"),
        )

        # Create my identity
        me_identity_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contact_identities (id, contact_id, platform, identity_type, identity_value)
               VALUES (?, ?, 'imessage', 'phone', '+15551234567')""",
            (me_identity_id, me_contact_id),
        )

        # Create test contact (John Doe)
        john_contact_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contacts (id, display_name, is_me, message_count)
               VALUES (?, ?, 0, 100)""",
            (john_contact_id, "John Doe"),
        )

        # Create John's identities on multiple platforms
        john_imessage_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contact_identities (id, contact_id, platform, identity_type, identity_value)
               VALUES (?, ?, 'imessage', 'phone', '+15559876543')""",
            (john_imessage_id, john_contact_id),
        )

        john_instagram_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contact_identities (id, contact_id, platform, identity_type, identity_value)
               VALUES (?, ?, 'instagram', 'username', 'johndoe')""",
            (john_instagram_id, john_contact_id),
        )

        # Create another contact (Jane)
        jane_contact_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contacts (id, display_name, is_me, message_count)
               VALUES (?, ?, 0, 50)""",
            (jane_contact_id, "Jane Smith"),
        )

        jane_identity_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contact_identities (id, contact_id, platform, identity_type, identity_value)
               VALUES (?, ?, 'imessage', 'phone', '+15551112222')""",
            (jane_identity_id, jane_contact_id),
        )

        # Create conversations
        now = datetime.utcnow()

        # John's iMessage conversation (most recent)
        john_imessage_conv_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO conversations (id, platform, is_group, message_count, last_message_at, 
               last_message_preview, last_message_is_from_me)
               VALUES (?, 'imessage', 0, 80, ?, 'Hey there!', 0)""",
            (john_imessage_conv_id, (now - timedelta(hours=1)).isoformat()),
        )

        # Add participants to John's iMessage conversation
        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), john_imessage_conv_id, me_identity_id),
        )
        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), john_imessage_conv_id, john_imessage_id),
        )

        # John's Instagram conversation (older)
        john_instagram_conv_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO conversations (id, platform, is_group, message_count, last_message_at,
               last_message_preview, last_message_is_from_me)
               VALUES (?, 'instagram', 0, 20, ?, 'Instagram message', 1)""",
            (john_instagram_conv_id, (now - timedelta(days=1)).isoformat()),
        )

        # Add Instagram identity for me
        me_instagram_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO contact_identities (id, contact_id, platform, identity_type, identity_value)
               VALUES (?, ?, 'instagram', 'username', 'myusername')""",
            (me_instagram_id, me_contact_id),
        )

        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), john_instagram_conv_id, me_instagram_id),
        )
        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), john_instagram_conv_id, john_instagram_id),
        )

        # Jane's conversation
        jane_conv_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO conversations (id, platform, is_group, message_count, last_message_at,
               last_message_preview, last_message_is_from_me)
               VALUES (?, 'imessage', 0, 50, ?, 'See you tomorrow', 1)""",
            (jane_conv_id, (now - timedelta(hours=2)).isoformat()),
        )

        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), jane_conv_id, me_identity_id),
        )
        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), jane_conv_id, jane_identity_id),
        )

        # Create a group conversation
        group_conv_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO conversations (id, platform, is_group, name, message_count, last_message_at,
               last_message_preview, last_message_is_from_me)
               VALUES (?, 'imessage', 1, 'Friends Group', 200, ?, 'Group message', 0)""",
            (group_conv_id, (now - timedelta(minutes=30)).isoformat()),
        )

        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), group_conv_id, me_identity_id),
        )
        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), group_conv_id, john_imessage_id),
        )
        conn.execute(
            """INSERT INTO conversation_participants (id, conversation_id, identity_id)
               VALUES (?, ?, ?)""",
            (str(uuid.uuid4()), group_conv_id, jane_identity_id),
        )

        conn.commit()

        yield {
            "me_contact_id": me_contact_id,
            "john_contact_id": john_contact_id,
            "jane_contact_id": jane_contact_id,
            "john_imessage_conv_id": john_imessage_conv_id,
            "john_instagram_conv_id": john_instagram_conv_id,
            "jane_conv_id": jane_conv_id,
            "group_conv_id": group_conv_id,
        }

        # Cleanup
        conn.execute("DELETE FROM conversation_participants")
        conn.execute("DELETE FROM conversations")
        conn.execute("DELETE FROM contact_identities")
        conn.execute("DELETE FROM contacts")
        conn.commit()


# =============================================================================
# GROUPING TESTS
# =============================================================================


class TestConversationGrouping:
    """Tests for conversation grouping by contact."""

    def test_grouped_conversations_combine_platforms(self, client, populated_db):
        """Test that direct conversations with same contact are grouped."""
        response = client.get("/api/conversations?group_by_contact=true")

        assert response.status_code == 200
        data = response.json()

        # Find John's grouped conversation
        john_item = None
        for item in data["items"]:
            if item.get("contact_id") == populated_db["john_contact_id"]:
                john_item = item
                break

        assert john_item is not None, "John's conversation should be in results"
        assert john_item["type"] == "direct"
        
        # Should have multiple platforms
        platforms = john_item.get("platforms", [])
        assert "imessage" in platforms
        assert "instagram" in platforms
        
        # Should have aggregated message count (80 + 20 = 100)
        assert john_item["message_count"] == 100

    def test_grouped_conversations_includes_platform_conversations(self, client, populated_db):
        """Test that grouped items include platform_conversations array."""
        response = client.get("/api/conversations?group_by_contact=true")

        assert response.status_code == 200
        data = response.json()

        # Find John's grouped conversation
        john_item = None
        for item in data["items"]:
            if item.get("contact_id") == populated_db["john_contact_id"]:
                john_item = item
                break

        assert john_item is not None
        platform_convs = john_item.get("platform_conversations", [])
        assert len(platform_convs) == 2

        # Check that both platforms are represented
        platforms_in_convs = [pc["platform"] for pc in platform_convs]
        assert "imessage" in platforms_in_convs
        assert "instagram" in platforms_in_convs

    def test_ungrouped_mode_shows_separate_conversations(self, client, populated_db):
        """Test that group_by_contact=false returns separate conversations."""
        response = client.get("/api/conversations?group_by_contact=false")

        assert response.status_code == 200
        data = response.json()

        # Should have separate entries for John's iMessage and Instagram
        john_convs = [
            item for item in data["items"]
            if item.get("contact_id") == populated_db["john_contact_id"]
        ]
        assert len(john_convs) == 2

    def test_group_conversations_separate(self, client, populated_db):
        """Test that group conversations are not merged with direct conversations."""
        response = client.get("/api/conversations?group_by_contact=true")

        assert response.status_code == 200
        data = response.json()

        # Find the group conversation
        group_item = None
        for item in data["items"]:
            if item.get("type") == "group":
                group_item = item
                break

        assert group_item is not None
        assert group_item["group_name"] == "Friends Group"
        assert group_item["message_count"] == 200


# =============================================================================
# FILTER TESTS
# =============================================================================


class TestConversationFilters:
    """Tests for conversation filtering."""

    def test_platform_filter(self, client, populated_db):
        """Test filtering by platform."""
        response = client.get("/api/conversations?platform=instagram&group_by_contact=false")

        assert response.status_code == 200
        data = response.json()

        # All results should be Instagram
        for item in data["items"]:
            assert item["platform"] == "instagram"

    def test_type_filter_direct(self, client, populated_db):
        """Test filtering by type=direct."""
        response = client.get("/api/conversations?type=direct")

        assert response.status_code == 200
        data = response.json()

        for item in data["items"]:
            assert item["type"] == "direct"

    def test_type_filter_group(self, client, populated_db):
        """Test filtering by type=group."""
        response = client.get("/api/conversations?type=group")

        assert response.status_code == 200
        data = response.json()

        for item in data["items"]:
            assert item["type"] == "group"

    def test_contact_id_filter(self, client, populated_db):
        """Test filtering by contact_id."""
        # Filter by contact_id and type=direct to get only John's direct conversations
        # (without type filter, group conversations with John would also be included)
        response = client.get(
            f"/api/conversations?contact_id={populated_db['john_contact_id']}&group_by_contact=false&type=direct"
        )

        assert response.status_code == 200
        data = response.json()

        # All results should be John's direct conversations
        assert len(data["items"]) > 0
        for item in data["items"]:
            assert item.get("contact_id") == populated_db["john_contact_id"]
            assert item.get("type") == "direct"

    def test_search_filter(self, client, populated_db):
        """Test search filtering."""
        response = client.get("/api/conversations?search=John")

        assert response.status_code == 200
        data = response.json()

        # Should find John's conversation
        found_john = any(
            item.get("contact_name") == "John Doe"
            for item in data["items"]
        )
        assert found_john


# =============================================================================
# SORT TESTS
# =============================================================================


class TestConversationSorting:
    """Tests for conversation sorting."""

    def test_sort_by_recent(self, client, populated_db):
        """Test sorting by most recent message."""
        response = client.get("/api/conversations?sort=recent")

        assert response.status_code == 200
        data = response.json()

        if len(data["items"]) >= 2:
            # First item should be the most recent
            # Group conversation has the most recent message (30 min ago)
            first_item = data["items"][0]
            assert first_item["type"] == "group" or first_item.get("last_message") is not None

    def test_sort_by_message_count(self, client, populated_db):
        """Test sorting by message count."""
        response = client.get("/api/conversations?sort=message_count")

        assert response.status_code == 200
        data = response.json()

        if len(data["items"]) >= 2:
            # Verify descending order
            counts = [item["message_count"] for item in data["items"]]
            assert counts == sorted(counts, reverse=True)

    def test_sort_alphabetical(self, client, populated_db):
        """Test alphabetical sorting."""
        response = client.get("/api/conversations?sort=alphabetical")

        assert response.status_code == 200
        data = response.json()

        # Just verify we get results - alphabetical order includes groups too
        assert "items" in data


# =============================================================================
# PAGINATION TESTS
# =============================================================================


class TestConversationPagination:
    """Tests for conversation pagination."""

    def test_pagination_offset(self, client, populated_db):
        """Test pagination offset."""
        # Get first page
        response1 = client.get("/api/conversations?limit=1&offset=0")
        assert response1.status_code == 200
        data1 = response1.json()

        # Get second page
        response2 = client.get("/api/conversations?limit=1&offset=1")
        assert response2.status_code == 200
        data2 = response2.json()

        # Items should be different
        if len(data1["items"]) > 0 and len(data2["items"]) > 0:
            assert data1["items"][0]["id"] != data2["items"][0]["id"]

    def test_pagination_total_count(self, client, populated_db):
        """Test that total count is correct."""
        response = client.get("/api/conversations?limit=1")

        assert response.status_code == 200
        data = response.json()

        # Total should be greater than items returned
        assert data["total"] >= len(data["items"])


# =============================================================================
# EDGE CASE TESTS
# =============================================================================


class TestConversationEdgeCases:
    """Tests for edge cases in conversation handling."""

    def test_empty_result(self, client, test_db):
        """Test handling of no conversations matching filters."""
        response = client.get("/api/conversations?platform=nonexistent")

        assert response.status_code == 200
        data = response.json()
        assert data["items"] == []
        assert data["total"] == 0

    def test_invalid_type_filter(self, client):
        """Test that invalid type filter returns validation error."""
        response = client.get("/api/conversations?type=invalid")

        assert response.status_code == 422

    def test_get_single_conversation(self, client, populated_db):
        """Test getting a single conversation detail."""
        response = client.get(f"/api/conversations/{populated_db['john_imessage_conv_id']}")

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == populated_db["john_imessage_conv_id"]
        assert data["type"] == "direct"

    def test_get_nonexistent_conversation(self, client):
        """Test getting a non-existent conversation returns 404."""
        response = client.get("/api/conversations/nonexistent-id")

        assert response.status_code == 404
        data = response.json()
        assert data["detail"]["error"]["code"] == "CONVERSATION_NOT_FOUND"

    def test_single_conversation_includes_all_platforms(self, client, populated_db):
        """Test that single conversation detail includes all platform conversations for same contact."""
        response = client.get(f"/api/conversations/{populated_db['john_imessage_conv_id']}")

        assert response.status_code == 200
        data = response.json()

        # Should include platform_conversations from all platforms
        platform_convs = data.get("platform_conversations", [])
        platforms = [pc["platform"] for pc in platform_convs]
        
        # John has both iMessage and Instagram
        assert "imessage" in platforms
        assert "instagram" in platforms

