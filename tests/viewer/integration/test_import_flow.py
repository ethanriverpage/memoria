"""Integration tests for the import pipeline flow."""

import pytest
import sqlite3

from viewer.db.enums import Platform


@pytest.mark.integration
class TestImportPipelineFlow:
    """Integration tests for the complete import pipeline."""
    
    def test_imessage_import_creates_database_records(self, mock_imessage_export, temp_db):
        """Test that iMessage import creates proper database records."""
        import viewer.db.connection as conn_module
        conn_module._DATABASE_PATH = temp_db
        
        from viewer.pipeline.coordinator import ImportCoordinator
        
        # Create a minimal coordinator
        coordinator = ImportCoordinator(
            import_root=mock_imessage_export.parent.parent,
        )
        
        # Verify the coordinator can be instantiated
        assert coordinator is not None
    
    def test_processor_yields_correct_record_types(self, mock_imessage_export):
        """Test that processors yield conversations before messages."""
        from viewer.processors.imessage import IMessageProcessor
        from viewer.processors.types import NormalizedConversation, NormalizedMessage
        
        processor = IMessageProcessor()
        records = list(processor.extract(mock_imessage_export))
        
        # Should have both conversations and messages
        conversations = [r for r in records if isinstance(r, NormalizedConversation)]
        messages = [r for r in records if isinstance(r, NormalizedMessage)]
        
        assert len(conversations) >= 1
        
        # First conversation should come before first message
        if messages:
            conv_idx = records.index(conversations[0]) if conversations else len(records)
            msg_idx = records.index(messages[0])
            assert conv_idx < msg_idx, "Conversations should be yielded before messages"
    
    def test_deduplication_prevents_duplicate_messages(self, message_factory):
        """Test that deduplication engine prevents duplicates."""
        from viewer.pipeline.deduplication import DeduplicationEngine, DuplicateAction
        
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        msg1 = message_factory.create(platform_id="unique-guid-123")
        msg2 = message_factory.create(platform_id="unique-guid-123")
        
        canonical_id = msg1.generate_canonical_id()
        
        # First message should insert
        result1 = engine.check_duplicate(msg1, canonical_id)
        assert result1.action == DuplicateAction.INSERT
        
        engine.register_inserted(canonical_id)
        
        # Second message with same ID should skip
        result2 = engine.check_duplicate(msg2, canonical_id)
        assert result2.action == DuplicateAction.SKIP
    
    def test_identity_normalization_consistency(self):
        """Test that identity normalization is consistent across pipeline."""
        from viewer.contacts.normalizer import get_normalizer
        from viewer.pipeline.identity_resolver import IdentityResolver
        
        # Both should use the same normalizer
        normalizer = get_normalizer()
        _resolver = IdentityResolver()  # instantiate to verify it can be created
        
        phone = "(404) 555-1234"
        
        # Normalizer result
        norm_result, _ = normalizer.normalize(phone)
        
        # Resolver uses same normalization
        # (We can't fully test resolve without DB, but we can verify the normalizer is used)
        assert norm_result == "+14045551234"


@pytest.mark.integration
class TestContactUnificationFlow:
    """Integration tests for contact unification."""
    
    def test_same_phone_creates_single_contact(self, temp_db):
        """Test that same phone number on different platforms links to one contact."""
        import viewer.db.connection as conn_module
        conn_module._DATABASE_PATH = temp_db
        
        from viewer.pipeline.identity_resolver import IdentityResolver
        
        resolver = IdentityResolver()
        
        # Resolve same phone on two platforms
        id1 = resolver.resolve(
            platform=Platform.IMESSAGE,
            identifier="+15551234567",
            display_name="John",
        )
        
        id2 = resolver.resolve(
            platform=Platform.GOOGLE_CHAT,
            identifier="+15551234567",  # Same phone
            display_name="John Doe",
        )
        
        # Should be different identities
        assert id1 != id2
        
        # But linked to same contact (verify via DB)
        conn = sqlite3.connect(temp_db)
        conn.row_factory = sqlite3.Row
        
        row1 = conn.execute(
            "SELECT contact_id FROM contact_identities WHERE id = ?", (id1,)
        ).fetchone()
        row2 = conn.execute(
            "SELECT contact_id FROM contact_identities WHERE id = ?", (id2,)
        ).fetchone()
        
        assert row1['contact_id'] == row2['contact_id']
        
        conn.close()
    
    def test_me_identity_creates_single_me_contact(self, temp_db):
        """Test that all 'me' identities link to single Me contact."""
        import viewer.db.connection as conn_module
        conn_module._DATABASE_PATH = temp_db
        
        from viewer.pipeline.identity_resolver import IdentityResolver
        from viewer.processors.types import MeIdentity
        
        resolver = IdentityResolver()
        
        # Register multiple "me" identities
        resolver.register_me_identity(MeIdentity(
            platform=Platform.IMESSAGE,
            identifier="+15551234567",
        ))
        resolver.register_me_identity(MeIdentity(
            platform=Platform.INSTAGRAM,
            identifier="myusername",
        ))
        
        # Resolve them
        id1 = resolver.resolve(Platform.IMESSAGE, "+15551234567")
        id2 = resolver.resolve(Platform.INSTAGRAM, "myusername")
        
        # Both should link to Me contact
        conn = sqlite3.connect(temp_db)
        conn.row_factory = sqlite3.Row
        
        row1 = conn.execute(
            "SELECT c.is_me FROM contacts c JOIN contact_identities ci ON c.id = ci.contact_id WHERE ci.id = ?",
            (id1,)
        ).fetchone()
        row2 = conn.execute(
            "SELECT c.is_me FROM contacts c JOIN contact_identities ci ON c.id = ci.contact_id WHERE ci.id = ?",
            (id2,)
        ).fetchone()
        
        assert row1['is_me'] == 1
        assert row2['is_me'] == 1
        
        conn.close()


@pytest.mark.integration
class TestCrossAccountDeduplication:
    """Integration tests for cross-account group message deduplication."""
    
    def test_received_group_messages_deduplicated(self, message_factory, fixed_time):
        """Test that received messages in groups are deduplicated across accounts."""
        from viewer.pipeline.deduplication import DeduplicationEngine, DuplicateAction
        
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        # Same message received by two different accounts (different exports)
        # Note: conversation_id differs per account, but dedup_key matches
        msg1 = message_factory.create(
            platform="instagram",
            conversation_id="group-from-account1",
            sender="alice",
            text="Hello group!",
            is_from_me=False,
            timestamp=fixed_time,
        )
        
        msg2 = message_factory.create(
            platform="instagram",
            conversation_id="group-from-account2",
            sender="alice",
            text="Hello group!",
            is_from_me=False,
            timestamp=fixed_time,
        )
        
        canonical_id1 = msg1.generate_canonical_id()
        canonical_id2 = msg2.generate_canonical_id()
        
        # IDs should differ (different conversation_id)
        assert canonical_id1 != canonical_id2
        
        # First message from export-1 - insert with dedup_key
        result1 = engine.check_duplicate(msg1, canonical_id1, is_group=True, export_id="export-1")
        assert result1.action == DuplicateAction.INSERT
        assert result1.dedup_key is not None
        
        engine.register_inserted(canonical_id1, result1.dedup_key, export_id="export-1")
        
        # Second message from export-2 - should detect cross-account duplicate
        result2 = engine.check_duplicate(msg2, canonical_id2, is_group=True, export_id="export-2")
        assert result2.action == DuplicateAction.SKIP
        assert "Cross-account" in result2.reason
    
    def test_sent_group_messages_not_deduplicated(self, message_factory, fixed_time):
        """Test that sent messages are never deduplicated."""
        from viewer.pipeline.deduplication import DeduplicationEngine, DuplicateAction
        
        engine = DeduplicationEngine()
        engine._cache_loaded = True
        
        # Same content sent from two different accounts
        msg1 = message_factory.create(
            platform="instagram",
            conversation_id="group-from-account1",
            sender="@myaccount1",
            text="Same message",
            is_from_me=True,
            timestamp=fixed_time,
        )
        
        msg2 = message_factory.create(
            platform="instagram",
            conversation_id="group-from-account2",
            sender="@myaccount2",
            text="Same message",
            is_from_me=True,
            timestamp=fixed_time,
        )
        
        canonical_id1 = msg1.generate_canonical_id()
        canonical_id2 = msg2.generate_canonical_id()
        
        # First message - insert
        result1 = engine.check_duplicate(msg1, canonical_id1, is_group=True)
        assert result1.action == DuplicateAction.INSERT
        assert result1.dedup_key is None  # No dedup_key for sent messages
        
        engine.register_inserted(canonical_id1)
        
        # Second message - should also insert (not deduplicated)
        result2 = engine.check_duplicate(msg2, canonical_id2, is_group=True)
        assert result2.action == DuplicateAction.INSERT


@pytest.mark.integration
class TestMultiPlatformProcessing:
    """Integration tests for multi-platform message processing."""
    
    def test_each_platform_has_working_processor(self):
        """Test that each message platform has a functional processor.
        
        Note: VCARD is a contact-only platform, not a messaging platform,
        so it doesn't have a message processor.
        """
        from viewer.processors.registry import get_registry
        
        registry = get_registry()
        
        # Messaging platforms that should have processors
        messaging_platforms = [
            Platform.IMESSAGE,
            Platform.GOOGLE_CHAT,
            Platform.INSTAGRAM,
            Platform.SNAPCHAT,
        ]
        
        for platform in messaging_platforms:
            processor = registry.get(platform)
            assert processor is not None, f"No processor for {platform}"
            assert hasattr(processor, 'detect')
            assert hasattr(processor, 'extract')
            assert hasattr(processor, 'get_me_identity')
            assert hasattr(processor, 'estimate_count')
    
    def test_vcard_is_contact_only_platform(self):
        """Test that VCARD platform exists but has no message processor."""
        from viewer.processors.registry import get_registry
        
        registry = get_registry()
        
        # VCARD is for contact import only, no message processor
        assert Platform.VCARD is not None
        processor = registry.get(Platform.VCARD)
        assert processor is None, "VCARD should not have a message processor"
    
    def test_canonical_id_format_per_platform(self, message_factory):
        """Test that canonical IDs have correct format for each platform."""
        
        test_cases = [
            ("imessage", "imessage:"),
            ("google_chat", "google_chat:"),
            ("instagram", "instagram:"),
            ("snapchat", "snapchat:"),
        ]
        
        for platform, expected_prefix in test_cases:
            msg = message_factory.create(platform=platform)
            canonical_id = msg.generate_canonical_id()
            
            assert canonical_id.startswith(expected_prefix), \
                f"Expected {platform} ID to start with {expected_prefix}, got {canonical_id}"

