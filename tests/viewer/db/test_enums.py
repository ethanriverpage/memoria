"""Unit tests for database enums."""

import pytest

from viewer.db.enums import (
    Platform,
    IdentityType,
    MessageType,
    SystemAction,
    ImportStatus,
)


class TestPlatformEnum:
    """Tests for Platform enum."""
    
    def test_platform_has_all_expected_values(self):
        """Test that Platform has all expected platform values."""
        expected = {
            'imessage', 'google_chat', 'instagram', 'snapchat', 'vcard', 'discord',
            'google_voice', 'google_photos', 'snapchat_memories', 'instagram_media',
        }
        actual = {p.value for p in Platform}
        
        assert expected == actual
    
    def test_platform_values_are_lowercase(self):
        """Test that all platform values are lowercase for consistency."""
        for platform in Platform:
            assert platform.value == platform.value.lower()
    
    def test_platform_from_string(self):
        """Test creating Platform from string value."""
        assert Platform('imessage') == Platform.IMESSAGE
        assert Platform('instagram') == Platform.INSTAGRAM
        assert Platform('google_chat') == Platform.GOOGLE_CHAT
        assert Platform('snapchat') == Platform.SNAPCHAT
        assert Platform('vcard') == Platform.VCARD
    
    def test_platform_invalid_value_raises(self):
        """Test that invalid platform value raises ValueError."""
        with pytest.raises(ValueError):
            Platform('facebook')


class TestIdentityTypeEnum:
    """Tests for IdentityType enum."""
    
    def test_identity_type_has_all_expected_values(self):
        """Test that IdentityType has all expected values."""
        expected = {'phone', 'email', 'username'}
        actual = {t.value for t in IdentityType}
        
        assert expected == actual
    
    def test_identity_type_from_string(self):
        """Test creating IdentityType from string value."""
        assert IdentityType('phone') == IdentityType.PHONE
        assert IdentityType('email') == IdentityType.EMAIL
        assert IdentityType('username') == IdentityType.USERNAME


class TestMessageTypeEnum:
    """Tests for MessageType enum."""
    
    def test_message_type_has_all_expected_values(self):
        """Test that MessageType has all expected message types."""
        expected = {'text', 'media', 'audio', 'reaction', 'system', 'share', 'sticker', 'unavailable_content', 'unknown'}
        actual = {t.value for t in MessageType}
        
        assert expected == actual
    
    def test_message_type_from_string(self):
        """Test creating MessageType from string value."""
        assert MessageType('text') == MessageType.TEXT
        assert MessageType('media') == MessageType.MEDIA
        assert MessageType('reaction') == MessageType.REACTION
        assert MessageType('system') == MessageType.SYSTEM


class TestSystemActionEnum:
    """Tests for SystemAction enum."""
    
    def test_system_action_has_all_expected_values(self):
        """Test that SystemAction has all expected system actions."""
        expected = {
            'name_changed',
            'participant_added',
            'participant_removed',
            'participant_left',
            'photo_changed',
            'message_deleted',
            'message_unsent',
            'other',
        }
        actual = {a.value for a in SystemAction}
        
        assert expected == actual
    
    def test_system_action_from_string(self):
        """Test creating SystemAction from string value."""
        assert SystemAction('name_changed') == SystemAction.NAME_CHANGED
        assert SystemAction('participant_added') == SystemAction.PARTICIPANT_ADDED


class TestImportStatusEnum:
    """Tests for ImportStatus enum."""
    
    def test_import_status_has_all_expected_values(self):
        """Test that ImportStatus has all expected status values."""
        expected = {'pending', 'running', 'indexing', 'completed', 'failed', 'cancelled'}
        actual = {s.value for s in ImportStatus}
        
        assert expected == actual
    
    def test_import_status_from_string(self):
        """Test creating ImportStatus from string value."""
        assert ImportStatus('pending') == ImportStatus.PENDING
        assert ImportStatus('running') == ImportStatus.RUNNING
        assert ImportStatus('completed') == ImportStatus.COMPLETED
        assert ImportStatus('failed') == ImportStatus.FAILED
        assert ImportStatus('cancelled') == ImportStatus.CANCELLED
    
    def test_import_status_terminal_states(self):
        """Test identifying terminal import states."""
        terminal_states = {ImportStatus.COMPLETED, ImportStatus.FAILED, ImportStatus.CANCELLED}
        non_terminal_states = {ImportStatus.PENDING, ImportStatus.RUNNING}
        
        assert terminal_states.isdisjoint(non_terminal_states)

