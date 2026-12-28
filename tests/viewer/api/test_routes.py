"""Tests for API routes with actual HTTP requests."""

import pytest
import os
import tempfile
from pathlib import Path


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


# =============================================================================
# HEALTH ENDPOINT TESTS
# =============================================================================


class TestHealthEndpoints:
    """Tests for health check endpoints."""

    def test_root_endpoint_returns_api_info(self, client):
        """Test that root endpoint returns API information."""
        response = client.get("/")

        assert response.status_code == 200
        data = response.json()
        assert "name" in data
        assert "version" in data
        assert data["status"] == "running"

    def test_health_endpoint_returns_status(self, client):
        """Test that health endpoint returns health status."""
        response = client.get("/health")

        assert response.status_code == 200
        data = response.json()
        assert "status" in data
        assert "timestamp" in data
        assert "components" in data
        assert data["components"]["api"] == "operational"


# =============================================================================
# STATS ENDPOINT TESTS
# =============================================================================


class TestStatsEndpoints:
    """Tests for statistics endpoints."""

    def test_get_stats_returns_counts(self, client):
        """Test that stats endpoint returns message/contact/conversation counts."""
        response = client.get("/api/stats")

        assert response.status_code == 200
        data = response.json()
        assert "total_messages" in data
        assert "total_contacts" in data
        assert "total_conversations" in data
        assert "by_platform" in data
        assert "timeline" in data


# =============================================================================
# CONTACTS ENDPOINT TESTS
# =============================================================================


class TestContactsEndpoints:
    """Tests for contacts endpoints."""

    def test_list_contacts_returns_empty_initially(self, client):
        """Test that contacts list is empty initially."""
        response = client.get("/api/contacts")

        assert response.status_code == 200
        data = response.json()
        assert "items" in data
        assert "total" in data
        assert "offset" in data
        assert isinstance(data["items"], list)

    def test_list_contacts_with_pagination(self, client):
        """Test contacts pagination parameters."""
        response = client.get("/api/contacts?offset=0&limit=10")

        assert response.status_code == 200
        data = response.json()
        assert data["offset"] == 0

    def test_list_contacts_with_search(self, client):
        """Test contacts search parameter."""
        response = client.get("/api/contacts?search=test")

        assert response.status_code == 200

    def test_list_contacts_invalid_platform(self, client):
        """Test that invalid platform returns error."""
        response = client.get("/api/contacts?platform=invalid_platform")

        assert response.status_code == 400

    def test_get_contact_not_found(self, client):
        """Test that non-existent contact returns 404."""
        response = client.get("/api/contacts/nonexistent-id")

        assert response.status_code == 404
        data = response.json()
        assert "error" in data["detail"]
        assert data["detail"]["error"]["code"] == "CONTACT_NOT_FOUND"

    def test_search_contacts_endpoint(self, client):
        """Test contact search endpoint."""
        response = client.get("/api/contacts/search?q=test")

        assert response.status_code == 200
        data = response.json()
        assert "contacts" in data

    def test_suggested_matches_endpoint(self, client):
        """Test suggested matches endpoint."""
        response = client.get("/api/contacts/suggested-matches")

        assert response.status_code == 200
        data = response.json()
        assert "items" in data


# =============================================================================
# CONVERSATIONS ENDPOINT TESTS
# =============================================================================


class TestConversationsEndpoints:
    """Tests for conversations endpoints."""

    def test_list_conversations_returns_empty(self, client):
        """Test that conversations list works."""
        response = client.get("/api/conversations")

        assert response.status_code == 200
        data = response.json()
        assert "items" in data
        assert "total" in data
        assert "offset" in data

    def test_list_conversations_with_filters(self, client):
        """Test conversation filtering."""
        response = client.get("/api/conversations?type=direct&sort=recent")

        assert response.status_code == 200

    def test_list_conversations_platform_filter(self, client):
        """Test platform filter."""
        response = client.get("/api/conversations?platform=imessage")

        assert response.status_code == 200

    def test_get_conversation_not_found(self, client):
        """Test that non-existent conversation returns 404."""
        response = client.get("/api/conversations/nonexistent-id")

        assert response.status_code == 404
        data = response.json()
        assert data["detail"]["error"]["code"] == "CONVERSATION_NOT_FOUND"


# =============================================================================
# MESSAGES ENDPOINT TESTS
# =============================================================================


class TestMessagesEndpoints:
    """Tests for messages endpoints."""

    def test_list_messages_conversation_not_found(self, client):
        """Test messages for non-existent conversation."""
        response = client.get("/api/conversations/nonexistent/messages")

        assert response.status_code == 404

    def test_get_message_not_found(self, client):
        """Test get single message not found."""
        response = client.get("/api/messages/nonexistent-message")

        assert response.status_code == 404
        data = response.json()
        assert data["detail"]["error"]["code"] == "MESSAGE_NOT_FOUND"


# =============================================================================
# SEARCH ENDPOINT TESTS
# =============================================================================


class TestSearchEndpoints:
    """Tests for search endpoints."""

    def test_search_endpoint_requires_query(self, client):
        """Test that search requires a query parameter."""
        response = client.get("/api/search")

        # Should return error for missing query
        assert response.status_code in [400, 422]  # FastAPI validation error


# =============================================================================
# IMPORT ENDPOINT TESTS
# =============================================================================


class TestImportEndpoints:
    """Tests for import endpoints."""

    def test_get_import_status(self, client):
        """Test getting import status."""
        response = client.get("/api/import/status")

        assert response.status_code == 200
        data = response.json()
        assert "status" in data


# =============================================================================
# SETTINGS ENDPOINT TESTS
# =============================================================================


class TestSettingsEndpoints:
    """Tests for settings endpoints."""

    def test_get_settings(self, client):
        """Test getting settings."""
        response = client.get("/api/settings")

        assert response.status_code == 200


# =============================================================================
# MEDIA ENDPOINT TESTS
# =============================================================================


class TestMediaEndpoints:
    """Tests for media endpoints."""

    def test_get_attachment_not_found(self, client):
        """Test getting non-existent attachment."""
        response = client.get("/api/media/attachments/nonexistent")

        # Should return 404
        assert response.status_code == 404


# =============================================================================
# ERROR HANDLING TESTS
# =============================================================================


class TestErrorHandling:
    """Tests for API error handling."""

    def test_not_found_returns_json(self, client):
        """Test that 404 errors return proper JSON."""
        response = client.get("/api/contacts/does-not-exist")

        assert response.status_code == 404
        data = response.json()
        assert "detail" in data
        assert "error" in data["detail"]

    def test_invalid_parameters_return_error(self, client):
        """Test that invalid parameters return errors."""
        response = client.get("/api/conversations?type=invalid")

        # Should return 422 for validation error
        assert response.status_code == 422


# =============================================================================
# INTEGRATION TESTS
# =============================================================================


class TestAPIIntegration:
    """Integration tests across multiple endpoints."""

    def test_api_health_and_stats(self, client):
        """Test that health and stats endpoints work together."""
        # Get health
        health_resp = client.get("/health")
        assert health_resp.status_code == 200

        # If database is healthy, stats should work
        if health_resp.json()["components"]["database"] == "operational":
            stats_resp = client.get("/api/stats")
            assert stats_resp.status_code == 200
