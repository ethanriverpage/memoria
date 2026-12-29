"""Import coordinator - orchestrates the full import pipeline."""

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional
import threading

from uuid import uuid4
from viewer.db import (
    ImportLog,
    create_connection,
    get_connection,
    get_transaction,
    set_import_connection,
    clear_import_connection,
)
from viewer.db.enums import ImportStatus, Platform
from viewer.processors.base import BaseProcessor
from viewer.processors.registry import get_registry
from viewer.processors.types import (
    ExportInfo,
    ImportProgress,
    NormalizedConversation,
    NormalizedMediaItem,
    NormalizedMessage,
)
from .deduplication import get_dedup_engine, DuplicateAction
from .history import ImportHistoryManager
from .identity_resolver import IdentityResolver
from .instagram_import import (
    OLD_DATABASE,
    InstagramImporter,
    by_conversation,
    has_old_messages,
)
from .media_processor import MediaProcessor
from .media_writer import MediaWriter
from .message_writer import MessageWriter
from .moving import is_same_export
from .progress import ProgressTracker
from .reimport import ReimportHandler
from viewer.contacts.instagram_names import merge_deleted_users
from viewer.contacts.merger import TRIGGERED_BY_IMPORT
from viewer.contacts.vcard_importer import VCardImporter
from viewer.contacts.matcher import ContactMatcher
from viewer.contacts.stats import ContactStats

logger = logging.getLogger(__name__)

# Contacts in an export, or next to the exports
CONTACTS_FILE = "contacts.vcf"


class ImportCoordinator:
    """Orchestrates the full import pipeline: scan, process, track progress, handle errors, generate matches."""

    BATCH_SIZE = 5000  # Messages per transaction

    def __init__(
        self,
        import_root: Path = Path("import"),
    ):
        """Initialize import coordinator."""
        self.import_root = import_root

        self.registry = get_registry()
        self.identity_resolver = IdentityResolver()
        self.media_processor = MediaProcessor()
        self.media_writer = MediaWriter(self.media_processor)
        self.message_writer = MessageWriter()
        self.progress = ProgressTracker()

        self.dedup_engine = get_dedup_engine()
        self.reimport_handler = ReimportHandler()
        self.history_manager = ImportHistoryManager()
        self.contact_matcher = ContactMatcher()
        self._group_conversations: set[str] = set()

        self._cancel_requested = False
        self._current_import_id: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        """Check if an import is currently running."""
        return self._current_import_id is not None

    def get_status(self) -> ImportProgress:
        """Get current import status."""
        return self.progress.get_current()

    def cancel(self) -> bool:
        """Request cancellation of current import. Returns True if there was an import to cancel."""
        with self._lock:
            if self._current_import_id is None:
                return False
            self._cancel_requested = True
            return True

    def run(
        self,
        dry_run: bool = False,
        full_reimport: bool = False,
        on_progress: Optional[Callable[[ImportProgress], None]] = None,
        export_paths: Optional[list[str]] = None,
        import_id: Optional[str] = None,
    ) -> ImportLog:
        """
        Run import pipeline. Raises RuntimeError if import already running.

        Pass import_id to record the run under a log entry that already exists.
        """
        with self._lock:
            if self._current_import_id is not None:
                raise RuntimeError("Import already in progress")

            import_log = ImportLog(id=import_id) if import_id else ImportLog()
            self._current_import_id = import_log.id
            self._cancel_requested = False

        try:
            return self._run_import(
                import_log, dry_run, full_reimport, on_progress, export_paths
            )
        finally:
            self.progress.set_phase("complete")
            self._notify_progress(on_progress)
            with self._lock:
                self._current_import_id = None

    def reset_caches(self) -> None:
        """
        Forget everything remembered about the database.

        Contacts can be merged, claimed or cleared between imports, so IDs
        remembered from an earlier run may no longer exist.
        """
        self.dedup_engine.clear_cache()
        self.identity_resolver.clear_cache()
        self.message_writer.clear_cache()
        self._group_conversations.clear()

    def _run_import(
        self,
        import_log: ImportLog,
        dry_run: bool,
        full_reimport: bool,
        on_progress: Optional[Callable[[ImportProgress], None]],
        export_paths: Optional[list[str]] = None,
    ) -> ImportLog:
        """Internal import implementation."""

        self.progress.reset()
        self.reset_caches()
        self.progress.set_phase("scanning")
        self._notify_progress(on_progress)

        exports = self.registry.scan_import_directory(
            self.import_root, only=set(export_paths) if export_paths else None
        )
        if export_paths:
            logger.info(f"Filtered to {len(exports)} exports based on selected paths")

        # The one next to the exports can be imported even without message exports
        vcf_paths = [self.import_root / CONTACTS_FILE]
        if export_paths is not None and str(vcf_paths[0]) not in export_paths:
            vcf_paths = []  # Not selected
        # A folder is listed once per platform that it has
        folders = list(dict.fromkeys(export.path for export in exports))
        # Exports are sorted, so the same name wins every time if files disagree
        vcf_paths += [folder / CONTACTS_FILE for folder in folders]
        vcf_paths = [path for path in vcf_paths if path.is_file()]

        if not exports and not vcf_paths:
            import_log.status = ImportStatus.COMPLETED
            import_log.completed_at = datetime.now(timezone.utc)
            import_log.error_message = "No exports found"
            if not dry_run:
                self._save_import_log(import_log)
            return import_log

        total_messages = sum(e.estimated_messages for e in exports)
        self.progress.set_totals(len(exports), total_messages)

        import_log.export_paths = [str(folder) for folder in folders]

        if dry_run:
            import_log.status = ImportStatus.COMPLETED
            import_log.completed_at = datetime.now(timezone.utc)
            return import_log

        chosen = {path for path in export_paths or [] if not Path(path).is_file()}
        if full_reimport and (not exports or len(folders) < len(chosen)):
            import_log.status = ImportStatus.FAILED
            import_log.completed_at = datetime.now(timezone.utc)
            import_log.error_message = (
                "Nothing was deleted, as there are no messages to add instead"
            )
            self._save_import_log(import_log)
            return import_log

        if full_reimport:
            self.progress.set_phase("clearing")
            self._notify_progress(on_progress)
        if self._cancel_requested:  # Before anything was changed or deleted
            import_log.status = ImportStatus.CANCELLED
            import_log.completed_at = datetime.now(timezone.utc)
            self._save_import_log(import_log)
            return import_log
        if full_reimport:
            self.reimport_handler.full_clear()
            # Contacts stay, also of deleted users from an older version
            merge_deleted_users()

        # Import vCard contacts before message import to pre-populate names
        contact_errors = [
            f"{path.parent.name}/{path.name}: {error}"
            for path in vcf_paths
            if (error := self._import_vcard_contacts(path, import_log))
        ]
        self._notify_progress(on_progress)

        # Set up import-scoped connection for performance
        import_conn = create_connection()
        set_import_connection(import_conn)

        try:
            self.progress.set_phase("loading_cache")
            self._notify_progress(on_progress)
            self.dedup_engine.load_cache()
            self.identity_resolver.load_cache()
            self.media_processor.reset_used_files()

            # Pre-register all "me" identities to ensure correct linking in overlapping conversations
            for export in exports:
                if export.me_identity:
                    self.identity_resolver.register_me_identity(export.me_identity)
                    logger.info(
                        f"Pre-registered me identity: {export.me_identity.identifier}"
                    )

            self.progress.set_phase("importing")
            self._notify_progress(on_progress)
            import_log.status = ImportStatus.RUNNING
            self._save_import_log(import_log)

            errors: list[str] = []
            failed_folders: set[Path] = set()
            for export in exports:
                if self._cancel_requested:
                    break

                # One unreadable export must not stop the others
                try:
                    self._process_export(export, import_log, on_progress)
                except Exception as e:
                    logger.exception(f"Failed to import {export.path}")
                    errors.append(f"{export.path.name}: {e}")
                    failed_folders.add(export.path)
                    self._commit_pending(import_log)
                self.progress.complete_export()

            # A cancelled import keeps what it already wrote, so its
            # conversations need stats, participants and contacts too
            self.progress.set_phase("finalizing")
            self._notify_progress(on_progress)
            self.media_processor.recheck_missing()
            self.message_writer.link_unresolved_reactions()
            self.message_writer.update_all_conversation_stats()
            self.message_writer.populate_conversation_participants()
            self.message_writer.link_dm_conversations_to_contacts()
            ContactStats().recalculate_all()

            if not self._cancel_requested:
                self.progress.set_phase("matching_contacts")
                self._notify_progress(on_progress)
                self._generate_suggested_matches(import_log)

            if self._cancel_requested:
                import_log.status = ImportStatus.CANCELLED
            elif (errors or contact_errors) and len(failed_folders) == len(folders):
                import_log.status = ImportStatus.FAILED
            else:
                import_log.status = ImportStatus.COMPLETED
            if errors or contact_errors:
                import_log.error_message = "; ".join(contact_errors + errors)

        except Exception as e:
            logger.exception("Import failed")
            import_log.status = ImportStatus.FAILED
            import_log.error_message = str(e)

        finally:
            # Clean up import connection
            import_conn.commit()
            clear_import_connection()
            import_conn.close()

        import_log.completed_at = datetime.now(timezone.utc)
        self._save_import_log(import_log)

        return import_log

    def _process_export(
        self,
        export: ExportInfo,
        import_log: ImportLog,
        on_progress: Optional[Callable[[ImportProgress], None]],
    ) -> None:
        """Process a single export through the pipeline."""

        if export.platform == Platform.INSTAGRAM:
            with get_connection() as conn:
                if has_old_messages(conn):
                    raise RuntimeError(OLD_DATABASE)

        logger.info(f"Processing export: {export.path}")
        self.progress.set_current_export(str(export.path), export.platform.value)
        self._notify_progress(on_progress)

        processor = self.registry.get(export.platform)
        if processor is None:
            logger.error(f"No processor for platform: {export.platform}")
            return

        # Register this export and get its ID for source tracking
        export_id = self._register_export(export)

        # Set up "me" identity
        if export.me_identity:
            self.identity_resolver.register_me_identity(export.me_identity)

        if export.platform == Platform.INSTAGRAM:
            self._process_instagram(export, processor, import_log, export_id, on_progress)
            self._update_export_message_count(export_id)
            return

        # Process records in batches
        batch: list[NormalizedMessage] = []
        media: list[NormalizedMediaItem] = []
        conversations_seen: set[str] = set()

        for record in processor.extract(export.path):
            if self._cancel_requested:
                break

            if isinstance(record, NormalizedConversation):
                # Ensure conversation exists
                if record.platform_id not in conversations_seen:
                    self._ensure_conversation(record, export_id)
                    conversations_seen.add(record.platform_id)

            elif isinstance(record, NormalizedMessage):
                batch.append(record)

                if len(batch) >= self.BATCH_SIZE:
                    self._process_batch(batch, import_log, export_id)
                    batch = []
                    self._notify_progress(on_progress)

            elif isinstance(record, NormalizedMediaItem):
                media.append(record)

                if len(media) >= self.media_writer.BATCH_SIZE:
                    self._count(import_log, *self.media_writer.write(media, export_id))
                    media = []
                    self._notify_progress(on_progress)

        # Process remaining batch, including messages read before a cancel
        if batch:
            self._process_batch(batch, import_log, export_id)
        if media:
            self._count(import_log, *self.media_writer.write(media, export_id))

        # Update export message count
        self._update_export_message_count(export_id)

    def _process_instagram(
        self,
        export: ExportInfo,
        processor: BaseProcessor,
        import_log: ImportLog,
        export_id: str,
        on_progress: Optional[Callable[[ImportProgress], None]],
    ) -> None:
        """Process an Instagram export, one conversation at a time."""
        importer = InstagramImporter(
            self.identity_resolver,
            self.media_processor,
            self.message_writer,
            self.dedup_engine,
            processor,
            export_id,
            export.path,
        )
        for conversation, messages in by_conversation(processor.extract(export.path)):
            if self._cancel_requested:
                break
            try:
                added, skipped, failed = importer.write(conversation, messages)
            except Exception:
                # One broken conversation must not stop the others
                logger.exception("Failed to import an Instagram conversation")
                self.message_writer.discard_pending()
                added, skipped, failed = 0, 0, len(messages)
            self._count(import_log, added, skipped, failed)
            self._notify_progress(on_progress)
        importer.finish()

    def _count(
        self, import_log: ImportLog, added: int, skipped: int, failed: int
    ) -> None:
        """Count messages, or photos and videos, that were written together."""
        import_log.messages_added += added
        import_log.messages_skipped += skipped
        import_log.messages_failed += failed
        for count, increment in (
            (added, self.progress.increment_added),
            (skipped, self.progress.increment_skipped),
            (failed, self.progress.increment_failed),
        ):
            for _ in range(count):
                increment()

    def _process_batch(
        self,
        messages: list[NormalizedMessage],
        import_log: ImportLog,
        export_id: Optional[str] = None,
    ) -> None:
        """Process a batch of messages through the pipeline."""

        for msg in messages:
            try:
                canonical_id = msg.generate_canonical_id()

                is_group = self._is_group_conversation(msg.conversation_id)
                dedup_result = self.dedup_engine.check_duplicate(
                    msg, canonical_id, is_group, export_id
                )

                if dedup_result.action == DuplicateAction.SKIP:
                    # Data packages from Discord have no files, but other exports do
                    if msg.platform == Platform.DISCORD:
                        self.media_processor.fill_missing(canonical_id, msg.attachments)
                    import_log.messages_skipped += 1
                    self.progress.increment_skipped()
                    continue

                if dedup_result.action == DuplicateAction.INSERT_VERSION:
                    canonical_id = dedup_result.new_id

                # Resolve sender identity (None for system messages without identifiable sender)
                if msg.sender_identifier is not None:
                    sender_identity_id = self.identity_resolver.resolve(
                        platform=msg.platform,
                        identifier=msg.sender_identifier,
                        display_name=msg.raw_metadata.get("sender_display_name"),
                    )
                else:
                    sender_identity_id = None

                attachments = []
                for att_ref in msg.attachments:
                    attachment = self.media_processor.process(
                        att_ref,
                        msg.platform,
                        msg.conversation_id,
                    )
                    attachments.append(attachment)

                self.message_writer.write(
                    canonical_id=canonical_id,
                    message=msg,
                    sender_identity_id=sender_identity_id,
                    attachments=attachments,
                    dedup_key=dedup_result.dedup_key,
                    export_id=export_id,
                )

                self.dedup_engine.register_inserted(
                    canonical_id, dedup_result.dedup_key, export_id
                )

                import_log.messages_added += 1
                self.progress.increment_added()

            except Exception as e:
                logger.warning(f"Failed to process message: {e}")
                import_log.messages_failed += 1
                self.progress.increment_failed()

        self._commit_pending(import_log)

    def _commit_pending(self, import_log: ImportLog) -> None:
        """Write queued messages, recounting any that the database refused."""
        failed = self.message_writer.commit()
        for canonical_id, dedup_key in failed:
            self.dedup_engine.forget(canonical_id, dedup_key)
        if failed:
            import_log.messages_added -= len(failed)
            import_log.messages_failed += len(failed)
            self.progress.mark_added_as_failed(len(failed))

    def _ensure_conversation(
        self, conv: NormalizedConversation, export_id: Optional[str] = None
    ) -> str:
        """Ensure conversation exists in database, return its ID. Creates participant records if specified."""
        if conv.is_group:
            self._group_conversations.add(conv.platform_id)

        conv_id = self.message_writer.ensure_conversation(conv, export_id=export_id)

        if conv.participant_identifiers:
            self._create_participants_for_conversation(conv_id, conv)

        return conv_id

    def _create_participants_for_conversation(
        self, conv_id: str, conv: NormalizedConversation
    ) -> None:
        """Create participant records for conversation's participant_identifiers."""

        for identifier in conv.participant_identifiers:
            if not identifier:
                continue

            if identifier in conv.participant_display_names:
                display_name = conv.participant_display_names[identifier]
            elif identifier.startswith("deleted_user:"):
                display_name = "Deleted User"
            else:
                display_name = identifier

            identity_id = self.identity_resolver.resolve(
                platform=conv.platform,
                identifier=identifier,
                display_name=display_name,
            )

            with get_transaction() as conn:
                existing = conn.execute(
                    """SELECT id FROM conversation_participants 
                       WHERE conversation_id = ? AND identity_id = ?""",
                    (conv_id, identity_id),
                ).fetchone()

                if not existing:
                    conn.execute(
                        """INSERT INTO conversation_participants (id, conversation_id, identity_id)
                           VALUES (?, ?, ?)""",
                        (str(uuid4()), conv_id, identity_id),
                    )

    def _is_group_conversation(self, conversation_id: str) -> bool:
        """Check if conversation is a group chat (for cross-account deduplication)."""
        return conversation_id in self._group_conversations

    def _generate_suggested_matches(self, import_log: ImportLog) -> None:
        """Generate suggested contact matches after import completes."""
        try:
            logger.info("Generating suggested contact matches...")

            suggestions = self.contact_matcher.generate_suggestions(
                triggered_by=TRIGGERED_BY_IMPORT
            )
            saved = self.contact_matcher.save_suggestions(suggestions)

            if saved > 0:
                logger.info(f"Generated {saved} new suggested contact matches")
            else:
                logger.debug("No new suggested matches found")

        except Exception as e:
            logger.warning(f"Error generating suggested matches: {e}")

    def _import_vcard_contacts(
        self, vcf_path: Path, import_log: ImportLog
    ) -> Optional[str]:
        """Import contacts from a vCard file (before messages, to pre-populate names).

        Returns the error if it failed, which must not stop the messages.
        """
        logger.info(f"Importing contacts from {vcf_path}")
        self.progress.set_phase("importing_contacts")

        try:
            importer = VCardImporter()
            stats = importer.import_file(vcf_path)

            import_log.contacts_created += stats.get("contacts_created", 0)
            import_log.contacts_merged += stats.get("contacts_updated", 0)

            logger.info(
                f"vCard import complete: {stats['contacts_created']} created, "
                f"{stats['contacts_updated']} updated"
            )
        except Exception as e:
            logger.warning(f"vCard import failed: {e}")
            return str(e)
        return None

    def _save_import_log(self, import_log: ImportLog) -> None:
        """Save import log to database."""
        self.message_writer.save_import_log(import_log)

    def _register_export(self, export: ExportInfo) -> str:
        """Register an export in the exports table and return its ID."""
        full_path = str(export.path)
        platform = export.platform.value
        # Named after the folder, or something longer if that name is
        # already taken by a different export
        names = [
            export.path.name,
            f"{export.path.parent.name}/{export.path.name}",
            full_path,
        ]

        with get_transaction() as conn:
            # Older imports could only read a Takeout folder itself
            row = conn.execute(
                "SELECT id FROM exports WHERE platform = ? AND full_path IN (?, ?) "
                "ORDER BY full_path = ? DESC",
                (platform, full_path, str(export.path / "Takeout"), full_path),
            ).fetchone()
            if row is not None:
                self._update_export(conn, row["id"], names[0], full_path)
                return row["id"]

            for name in names:
                row = conn.execute(
                    "SELECT id, platform, full_path FROM exports WHERE path = ?", (name,)
                ).fetchone()

                if row is None:
                    export_id = str(uuid4())
                    conn.execute(
                        """
                        INSERT INTO exports (id, path, full_path, platform, imported_at)
                        VALUES (?, ?, ?, ?, datetime('now'))
                        """,
                        (export_id, name, full_path, platform),
                    )
                    logger.info(f"Registered new export: {name} -> {export_id}")
                    break

                if row["platform"] == platform and is_same_export(
                    Path(row["full_path"]), export.path
                ):
                    export_id = row["id"]
                    self._update_export(conn, export_id, name, full_path)
                    logger.debug(f"Found existing export: {name} -> {export_id}")
                    break

                if row["full_path"] == full_path:
                    # The same folder, for something else that is in it
                    names.insert(names.index(name) + 1, f"{name} ({platform})")
            else:
                raise RuntimeError(f"Could not register export {full_path}")

        return export_id

    @staticmethod
    def _update_export(
        conn: sqlite3.Connection, export_id: str, name: str, full_path: str
    ) -> None:
        """Store where an export is now, and its name unless another one has it."""
        conn.execute("UPDATE exports SET full_path = ? WHERE id = ?", (full_path, export_id))
        conn.execute(
            "UPDATE exports SET path = ? WHERE id = ? "
            "AND NOT EXISTS (SELECT 1 FROM exports WHERE path = ?)",
            (name, export_id, name),
        )

    def _update_export_message_count(self, export_id: str) -> None:
        """Update how many messages, or photos and videos, came from an export."""
        with get_transaction() as conn:
            conn.execute(
                """
                UPDATE exports SET message_count =
                    (SELECT COUNT(*) FROM messages WHERE export_id = ?)
                    + (SELECT COUNT(*) FROM media_items WHERE export_id = ?)
                WHERE id = ?
                """,
                (export_id, export_id, export_id),
            )

    def _notify_progress(
        self,
        callback: Optional[Callable[[ImportProgress], None]],
    ) -> None:
        """Notify progress callback if provided."""
        if callback:
            callback(self.progress.get_current())
