"""
Google Voice Messages Media Processor

This processor is designed to be used through memoria.py.
It handles renaming Google Voice message media files, embedding metadata, and updating filesystem timestamps.
"""

import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from common.dedup.service import (
    get_canonical_timestamp,
    save_dedup_metadata,
)
from common.dedup.description import (
    SourceEntry,
    build_messages_description,
    PLATFORM_GOOGLE,
    SERVICE_VOICE,
)
from common.failures import FailureTracker
from common.files.naming import FilenameGenerator
from common.files.written import Source, listed_sources
from common.files.utils import short_path
from common.media.exiftool import (
    DescriptionWriteSpec,
    MetadataWriteRequest,
    PREAMBLE_WITH_IGNORE_ERRORS,
    build_datetime_tags,
)
from common.output.logging import get_processor_logger
from common.output.paths import OutputInfo
from common.output.summary import print_processing_summary
from common.processing import process_batches_threaded
from common.processing.occurrences import Occurrence, group_by_media
from processors.base import MediaCopyTask, ProcessorBase
from processors.google_voice.preprocess import GoogleVoicePreprocessor

# Standard logger for worker processes and exception logging
logger = logging.getLogger(__name__)
# Standardized processor logger for consistent output
log = get_processor_logger(__name__)


# ============================================================================
# Processor Detection and Registration (for unified memoria.py)
# ============================================================================


class GoogleVoiceProcessor(ProcessorBase):
    """Processor for Google Voice exports"""

    @staticmethod
    def detect(input_path: Path) -> bool:
        """Check if this processor can handle the input directory.

        Detection criteria for Google Voice:
        - Directory contains 'Voice/Calls/' subdirectory (raw)
          OR 'Takeout/Voice/Calls/' (Takeout)
        - Calls directory contains HTML files with pattern:
          <number or contact name> - Text - YYYY-MM-DDTHH_MM_SSZ.html
          Group Conversation - YYYY-MM-DDTHH_MM_SSZ.html
        """
        try:
            voice_dir = input_path / "Voice"
            calls_dir = voice_dir / "Calls"
            if not calls_dir.exists() or not calls_dir.is_dir():
                # Google Takeout structure
                voice_dir = input_path / "Takeout" / "Voice"
                calls_dir = voice_dir / "Calls"

            # Check if Voice/Calls structure exists
            if not voice_dir.exists() or not voice_dir.is_dir():
                return False

            if not calls_dir.exists() or not calls_dir.is_dir():
                return False

            # Check for at least one HTML file matching the Voice pattern
            # Saved contacts appear by name instead of by number
            voice_pattern = re.compile(
                r"^(?:.+ - Text|Group Conversation) - \d{4}-\d{2}-\d{2}T\d{2}_\d{2}_\d{2}Z\.html$"
            )

            for file_path in calls_dir.iterdir():
                if file_path.is_file() and voice_pattern.match(file_path.name):
                    return True

            return False

        except Exception as e:
            log.detection_failed("Google Voice", e)
            return False

    @staticmethod
    def get_name() -> str:
        return "Google Voice"

    @staticmethod
    def get_priority() -> int:
        # Fast processor (~seconds) - run early when multiple processors match (e.g., Takeout)
        return 95

    @staticmethod
    def get_output_info() -> OutputInfo:
        return OutputInfo(
            platform="Google",
            service="voice",
            username_prefix="google",
        )

    @staticmethod
    def supports_dedup() -> bool:
        return True

    @staticmethod
    def needs_preprocessing(input_dir: str) -> bool:
        """Check if Google Voice export needs preprocessing."""
        # Check if already preprocessed
        if GoogleVoiceProcessor.is_preprocessed_export_dir(
            Path(input_dir), container_key="conversations"
        ):
            return False

        # Check for raw export structure (Voice/Calls/ directory)
        input_path = Path(input_dir)
        voice_dir = input_path / "Voice" / "Calls"
        takeout_voice_dir = input_path / "Takeout" / "Voice" / "Calls"
        if voice_dir.exists() or takeout_voice_dir.exists():
            return True

        return False

    @staticmethod
    def preprocess(input_dir: str, cache_dir: str, **kwargs) -> Optional[str]:
        """Run preprocessing on raw Google Voice export."""
        input_path = Path(input_dir)
        cache_path = Path(cache_dir)
        threads = kwargs.get("threads")

        logger.info("Preprocessing Google Voice export to: %s", cache_path)

        cache_path.mkdir(parents=True, exist_ok=True)

        preprocessor = GoogleVoicePreprocessor(
            export_path=input_path,
            output_dir=cache_path,
            threads=threads,
        )

        if preprocessor.run():
            return str(cache_path)
        return None

    @staticmethod
    def build_catalog(input_dir: str, **kwargs):
        """Build catalog of files with hashes and metadata.

        Requires preprocessed directory with metadata.json and source_path fields.

        Args:
            input_dir: Path to preprocessed input directory
            **kwargs: Additional arguments (threads)

        Yields:
            Catalog entries with processor name and file data.
        """
        input_path = Path(input_dir)
        threads = kwargs.get("threads", 4)

        export_username = _read_export_username(input_path)

        def extract_preprocessed_metadata(entry: Dict[str, Any]) -> Dict[str, Any]:
            """Extract metadata from preprocessed entry."""
            result: Dict[str, Any] = {}
            if "conversation_details" in entry:
                result["conversation"] = _conversation_label(
                    entry["conversation_details"]
                )
            if "sender" in entry:
                result["sender"] = _sender_name(entry["sender"], export_username)
            if "timestamp" in entry:
                result["timestamp"] = entry["timestamp"]
            return result

        catalog_iter = GoogleVoiceProcessor.catalog_from_preprocessed_if_available(
            processor_name="Google Voice",
            input_path=input_path,
            threads=threads,
            metadata_extractor=extract_preprocessed_metadata,
            container_key="conversations",
        )
        if catalog_iter is not None:
            yield from catalog_iter
            return

        logger.warning("Directory not preprocessed, skipping catalog: %s", input_path)

    @classmethod
    def _process_impl(
        cls,
        input_dir: str,
        output_dir: str,
        dedup_manifest: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> bool:
        """Process Google Voice export."""
        return process_logic(
            input_dir=input_dir,
            output_dir=output_dir,
            threads=kwargs.get("threads"),
            dedup_manifest=dedup_manifest,
        )


# ============================================================================
# Helper Functions
# ============================================================================


def _sender_name(sender: Optional[str], export_username: Optional[str]) -> str:
    """Return how a sender is named in descriptions.

    Exports that were preprocessed before have the username of the export for messages
    that its owner sent, instead of "me".
    """
    return "me" if sender and sender == export_username else sender or ""


def _read_export_username(input_path: Path) -> Optional[str]:
    """Return the username in the metadata of a preprocessed export, if there is one."""
    metadata_file = input_path / "metadata.json"
    if not metadata_file.exists():
        return None
    metadata = GoogleVoiceProcessor.load_metadata(metadata_file, validate=False)
    return metadata.get("export_info", {}).get("export_username")


def _conversation_label(conversation: Dict[str, Any]) -> str:
    """Return how a conversation is named in descriptions."""
    name = conversation.get("conversation_name", "unknown")
    if conversation.get("conversation_type") == "group":
        return name
    return f"DM with {name}"


def _build_metadata_requests(
    file_info: List[
        Tuple[str, dict, List[Occurrence], str, Optional[str], Optional[str]]
    ],
) -> List[MetadataWriteRequest]:
    """Build MetadataWriteRequest objects for Google Voice files.

    Args:
        file_info: List of (file_path, message_data, occurrences, export_username,
                   content_hash, original_filename) tuples

    Returns:
        List of MetadataWriteRequest objects
    """
    requests: List[MetadataWriteRequest] = []

    for (
        file_path,
        message_data,
        occurrences,
        export_username,
        content_hash,
        original_filename,
    ) in file_info:
        # Build datetime tags (ISO format with Z suffix) using canonical timestamp
        datetime_tags = build_datetime_tags(message_data.get("canonical_timestamp"))

        # Build description using unified format
        default_description = build_messages_description(
            [
                SourceEntry(
                    processor=PLATFORM_GOOGLE,
                    username=export_username,
                    service=SERVICE_VOICE,
                    sender=_sender_name(
                        occurrence.message.get("sender"), export_username
                    ),
                    conversation=_conversation_label(occurrence.conversation),
                )
                for occurrence in occurrences
            ]
        )

        requests.append(
            MetadataWriteRequest(
                file_path=file_path,
                arg_preamble=PREAMBLE_WITH_IGNORE_ERRORS,
                datetime_tags=datetime_tags,
                gps=None,
                description=DescriptionWriteSpec(
                    default_description=default_description,
                ),
                processor_name="google_voice",
                content_hash=content_hash,
                original_filename=original_filename,
            )
        )

    return requests


def process_logic(
    input_dir,
    output_dir="final_googlevoice",
    threads=None,
    dedup_manifest: Optional[Dict[str, Any]] = None,
) -> bool:
    """Core processing logic for Google Voice exports.

    Expects input_dir to be preprocessed (via memoria.py preprocessing phase
    or by calling GoogleVoiceProcessor.preprocess() directly).

    Args:
        input_dir: Input directory (must be preprocessed)
        output_dir: Output directory for processed files
        threads: Number of parallel threads (None = auto-detect)
        dedup_manifest: Optional deduplication manifest for filtering secondary files

    Returns:
        True if processing succeeded, False otherwise.
    """
    # Check for exiftool
    if not GoogleVoiceProcessor.check_dependencies():
        return False

    log.processor_start("Google Voice Messages Media Processor")

    # Require preprocessed input
    if not GoogleVoiceProcessor.is_preprocessed_export_dir(
        input_dir, container_key="conversations"
    ):
        logger.error(
            "Input directory is not preprocessed: %s. "
            "Call preprocess() first or run via memoria.py.",
            input_dir,
        )
        return False

    logger.info("Processing preprocessed directory: %s", short_path(input_dir))
    return _process_working_directory(input_dir, output_dir, threads, dedup_manifest)


def _process_working_directory(
    working_dir: str,
    output_dir: str,
    threads: Optional[int],
    dedup_manifest: Optional[Dict[str, Any]] = None,
) -> bool:
    # Configuration
    metadata_file = os.path.join(working_dir, "metadata.json")

    # Check for metadata file (should exist after preprocessing or if already preprocessed)
    if not os.path.exists(metadata_file):
        logger.error("Metadata file not found: %s", short_path(metadata_file))
        return False

    # Load metadata
    log.loading_metadata(short_path(metadata_file))
    metadata_json = GoogleVoiceProcessor.load_metadata(
        Path(metadata_file),
        validate=True,
        require_source_paths=True,
        processor_name="Google Voice",
    )

    export_info = metadata_json.get("export_info", {})
    conversations = metadata_json.get("conversations", [])

    # Count total messages with media
    total_media_files = sum(
        len(message.get("media_files", []))
        for conversation in conversations
        for message in conversation.get("messages", [])
    )

    log.found_items(len(conversations), "conversations")
    log.found_files(total_media_files, "media")

    # Extract export username from export_info (validated in load_metadata)
    export_username = export_info.get("export_username")
    log.export_username(export_username)

    # Initialize failure tracker for this export
    failure_tracker = FailureTracker(
        processor_name="Google Voice",
        export_directory=str(working_dir),
        report_namespace=Path(working_dir).name,
    )

    # Check for no media files (export-level soft-fail)
    if total_media_files == 0:
        return GoogleVoiceProcessor.finish_without_media(
            "Google Voice",
            Path(output_dir),
            failure_tracker,
            dedup_manifest,
        )

    # Create output directory (including parents)
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    # Determine number of threads
    from common.config.runtime import default_thread_count

    num_threads = threads if threads is not None else default_thread_count()
    log.using_threads(num_threads)

    # Pre-generate all output filenames to avoid race conditions
    log.generating_filenames()
    # Enable content hash suffix for cross-process uniqueness when in dedup mode
    filename_gen = FilenameGenerator(
        "google",
        export_username,
        service="voice",
        include_content_hash=(dedup_manifest is not None),
        output_dir=output_dir,
        compare=listed_sources(metadata_json),
    )
    processing_tasks = []

    skipped_dedup = 0
    skipped_secondary_files: list[str] = []
    missing_source_path = 0
    missing_examples: list[str] = []
    # Get file_hashes lookup table for dedup optimization
    file_hashes = metadata_json.get("file_hashes", {})

    for media_file, occurrences in group_by_media(conversations, file_hashes):
        content_hash = file_hashes.get(media_file)

        # The file is written once, for the earliest message that isn't left out
        kept = []
        for occurrence in occurrences:
            if not occurrence.source_path:
                missing_source_path += 1
                if len(missing_examples) < 5:
                    missing_examples.append(media_file)
            # Skip secondary files based on dedup manifest (using hash-based lookup)
            elif GoogleVoiceProcessor.should_skip_for_dedup(
                dedup_manifest, content_hash, "Google Voice", occurrence.source_path
            ):
                skipped_dedup += 1
                skipped_secondary_files.append(occurrence.source_path)
            else:
                kept.append(occurrence)
        if not kept:
            continue

        message = kept[0].message
        full_source_path = kept[0].source_path
        source_file_name = os.path.basename(full_source_path)

        # Get file extension
        file_ext = os.path.splitext(media_file)[1].lower()

        canonical_ts = get_canonical_timestamp(
            dedup_manifest, content_hash, message.get("timestamp")
        )
        if GoogleVoiceProcessor.track_missing_timestamp(
            failure_tracker, full_source_path, canonical_ts
        ):
            continue
        # Attachments of one message can have different dates: don't share the dict
        dated_message = {**message, "canonical_timestamp": canonical_ts}

        # Generate output filename using shared FilenameGenerator
        output_filename = filename_gen.generate(
            canonical_ts,
            file_ext,
            content_hash=content_hash,
            source=Source(full_source_path, content_hash),
        )

        # Get original filename for XMP:PreservedFileName embedding
        original_filename = source_file_name

        # Create task for shared worker (include content_hash and original_filename)
        processing_tasks.append(
            MediaCopyTask(
                source_path=full_source_path,
                dest_path=os.path.join(output_dir, output_filename),
                info_rest=(
                    dated_message,
                    occurrences,
                    export_username,
                    content_hash,
                    original_filename,
                ),
                timestamp_str=message.get("timestamp"),
            )
        )

    if skipped_dedup > 0:
        log.skipped_secondary(skipped_dedup)
    if missing_source_path > 0:
        logger.info(
            "Missing source_path for %d files (e.g. %s)",
            missing_source_path,
            ", ".join(missing_examples),
        )

    if not processing_tasks:
        return GoogleVoiceProcessor.finish_without_media(
            "Google Voice",
            Path(output_dir),
            failure_tracker,
            dedup_manifest,
            skipped_secondary_files,
        )

    filename_gen.save_sources()

    # Process media files in parallel
    log.processing_start(output_dir)

    # Use shared batch processing utility (copy files only)
    results = process_batches_threaded(
        tasks=processing_tasks,
        worker_fn=ProcessorBase.process_media_copy_batch,
        num_threads=num_threads,
        batch_size=100,
        description="Copying files",
    )

    # Collect successful files for EXIF processing
    collected = GoogleVoiceProcessor.collect_processing_results(
        results, failure_tracker=failure_tracker
    )

    log.copied_files(collected.success_count, collected.failed_count)

    # Correct file extensions and batch process EXIF metadata
    exif_rebuilt_count = 0
    if collected.file_paths:
        log.exif_batch_start()

        # Build metadata lookup for failure tracking
        file_info_map = {info[0]: info for info in collected.file_info}

        def metadata_for_file(file_path: str) -> Optional[dict]:
            info = file_info_map.get(file_path)
            return info[1] if info else None  # info[1] is message

        _, _, exif_rebuilt_count = GoogleVoiceProcessor.finalize_files(
            collected.file_paths,
            collected.file_info,
            _build_metadata_requests,
            dedup_manifest,
            path_index=0,
            failure_tracker=failure_tracker,
            metadata_for_file=metadata_for_file,
        )

        log.exif_written(len(collected.file_info))

    # Handle failures - move failed outputs and generate report
    failure_tracker.handle_failures(Path(output_dir))

    # Save dedup references for skipped secondary files
    if dedup_manifest and skipped_secondary_files:
        save_dedup_metadata(
            manifest=dedup_manifest,
            skipped_files=skipped_secondary_files,
            processor_name="Google Voice",
            output_dir=Path(output_dir),
        )

    # Print summary using shared utility
    print_processing_summary(
        success=collected.success_count,
        failed=collected.failed_count,
        total=len(processing_tasks),
        output_dir=output_dir,
        extra_stats={"EXIF structures rebuilt": exif_rebuilt_count},
    )
    return True
