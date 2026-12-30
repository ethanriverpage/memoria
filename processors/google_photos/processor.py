"""Google Photos Media Processor - handles renaming, metadata embedding, and timestamps."""

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from common.dedup.description import (
    SourceEntry,
    build_description,
    PLATFORM_GOOGLE,
    SERVICE_PHOTOS,
)
from common.config.runtime import default_thread_count
from common.dedup.service import (
    get_canonical_timestamp,
    save_dedup_metadata,
)
from common.failures import FailureTracker
from common.files.naming import FilenameGenerator
from common.files.written import Source, listed_sources
from common.files.types import MediaType, get_media_type
from common.media.exiftool import (
    DescriptionWriteSpec,
    GPSData,
    MetadataWriteRequest,
    PREAMBLE_WITH_IGNORE_ERRORS,
    build_datetime_tags,
)
from common.output.logging import get_processor_logger
from common.output.paths import OutputInfo
from common.output.summary import print_processing_summary
from common.output.progress import PHASE_PROCESS, progress_bar
from common.processing import process_batches_threaded
from processors.base import MediaCopyTask, ProcessorBase
from processors.google_photos.preprocess import GooglePhotosPreprocessor

# Standard logger for worker processes and exception logging
logger = logging.getLogger(__name__)
# Standardized processor logger for consistent output
log = get_processor_logger(__name__)


class GooglePhotosProcessor(ProcessorBase):
    """Processor for Google Photos exports."""

    @staticmethod
    def detect(input_path: Path) -> bool:
        """Check if this is a Google Photos export.

        Supported source layouts:
        - Raw (non-Takeout): <input>/Google Photos/...
        - Takeout: <input>/Takeout/Google Photos/...
        """
        try:
            photos_dir = input_path / "Google Photos"
            if not photos_dir.exists() or not photos_dir.is_dir():
                # Google Takeout structure
                photos_dir = input_path / "Takeout" / "Google Photos"

            # Check if Google Photos directory exists
            if not photos_dir.exists() or not photos_dir.is_dir():
                return False

            # Check for album folders within Google Photos
            # Need at least one subdirectory (album)
            albums = [d for d in photos_dir.iterdir() if d.is_dir()]

            return len(albums) > 0

        except Exception as e:
            log.detection_failed("Google Photos", e)
            return False

    @staticmethod
    def get_name() -> str:
        return "Google Photos"

    @staticmethod
    def get_priority() -> int:
        # Slower processor (~hours) - run later when multiple processors match (e.g., Takeout)
        return 60

    @staticmethod
    def get_output_info() -> OutputInfo:
        return OutputInfo(
            platform="Google",
            service="photos",
            username_prefix="google",
        )

    @staticmethod
    def supports_dedup() -> bool:
        return True

    @staticmethod
    def get_required_dependencies() -> List[str]:
        # Requires ffmpeg for large video metadata fallback when ExifTool
        # cannot rewrite in-place (e.g., "atom is too large for rewriting")
        return ["exiftool", "ffmpeg"]

    @staticmethod
    def needs_preprocessing(input_dir: str) -> bool:
        """Check if Google Photos export needs preprocessing."""
        # Google Photos can be processed directly from raw exports
        # (it reads JSON sidecars), but preprocessing is faster for large exports
        # Check if already preprocessed
        if GooglePhotosProcessor.is_preprocessed_export_dir(Path(input_dir)):
            return False

        # Check for raw export structure (Google Photos/ directory)
        input_path = Path(input_dir)
        photos_dir = input_path / "Google Photos"
        takeout_photos_dir = input_path / "Takeout" / "Google Photos"
        if photos_dir.exists() or takeout_photos_dir.exists():
            return True

        return False

    @staticmethod
    def preprocess(input_dir: str, cache_dir: str, **kwargs) -> Optional[str]:
        """Run preprocessing on raw Google Photos export."""
        input_path = Path(input_dir)
        cache_path = Path(cache_dir)
        threads = kwargs.get("threads")

        log.logger.info("Preprocessing Google Photos export to: %s", cache_path)

        cache_path.mkdir(parents=True, exist_ok=True)

        preprocessor = GooglePhotosPreprocessor(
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

        def extract_metadata(entry: Dict[str, Any]) -> Dict[str, Any]:
            """Extract metadata from preprocessed entry."""
            result: Dict[str, Any] = {}
            for key in ("albums", "gps", "people", "capture_timestamp"):
                if key in entry:
                    result[key] = entry[key]
            # Lets the dedup service keep both halves of a Live Photo together
            pair_keys = get_live_photo_pair_keys(entry)
            if pair_keys:
                result["live_photo_pair_keys"] = pair_keys
            return result

        catalog_iter = GooglePhotosProcessor.catalog_from_preprocessed_if_available(
            processor_name="Google Photos",
            input_path=input_path,
            threads=threads,
            metadata_extractor=extract_metadata,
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
        """Process Google Photos export."""
        return process_logic(
            input_dir=input_dir,
            output_dir=output_dir,
            threads=kwargs.get("threads"),
            dedup_manifest=dedup_manifest,
        )


def get_live_photo_group_key(media_data):
    """Generate a key to identify files that are part of the same live photo.

    Both halves share a timestamp and a filename stem. The timestamp alone is not
    enough: unrelated photos taken in the same second would be grouped together.
    """
    timestamp = media_data.get("capture_timestamp", "")
    original_filename = media_data.get("original_filename") or os.path.basename(
        media_data.get("source_path") or media_data.get("filename") or ""
    )
    return (timestamp, os.path.splitext(original_filename)[0])


def get_live_photo_pair_keys(media_data):
    """Return every key that may link this file to its Live Photo partner.

    Takeout can truncate the two filenames differently, but both halves are matched
    to the same JSON, so its title links them even when the stems differ.
    """
    timestamp, stem = get_live_photo_group_key(media_data)
    stems = {stem, os.path.splitext(media_data.get("title") or "")[0]}
    return sorted(f"{timestamp}|{name}" for name in stems if name)


def pair_live_photos(media_files):
    """Match each Live Photo video with its still.

    Takeout shortens long names differently for the two files, so the names on disk
    may differ; get_live_photo_pair_keys() also compares the original title. Edited
    copies share that title, so a still whose name on disk matches is preferred.

    Args:
        media_files: Entries from metadata.json

    Returns:
        Dict mapping id(entry) -> partner entry, in both directions
    """
    stills_by_key: Dict[str, List[dict]] = {}
    videos = []
    for media_data in media_files:
        media_type = get_media_type(media_data.get("filename") or "")
        if media_type == MediaType.VIDEO:
            videos.append(media_data)
        elif media_type == MediaType.IMAGE:
            for key in get_live_photo_pair_keys(media_data):
                stills_by_key.setdefault(key, []).append(media_data)

    partners: Dict[int, dict] = {}
    # Exact names first, so that a looser match cannot take another video's still
    for exact in (True, False):
        for video in videos:
            if id(video) in partners:
                continue
            group_key = get_live_photo_group_key(video)
            candidates = [
                still
                for key in get_live_photo_pair_keys(video)
                for still in stills_by_key.get(key, [])
                if id(still) not in partners
                and (not exact or get_live_photo_group_key(still) == group_key)
            ]
            if candidates:
                partners[id(video)] = candidates[0]
                partners[id(candidates[0])] = video
    return partners


def _build_metadata_requests(
    file_info: List[Tuple[str, dict, str, str, Optional[str], Optional[str]]],
) -> List[MetadataWriteRequest]:
    """Build MetadataWriteRequest objects for Google Photos files.

    Args:
        file_info: List of (file_path, media_data, album_name, export_username,
                   content_hash, original_filename) tuples

    Returns:
        List of MetadataWriteRequest objects
    """
    requests: List[MetadataWriteRequest] = []

    for (
        file_path,
        media_data,
        _album_name,
        export_username,
        content_hash,
        original_filename,
    ) in file_info:
        # Build datetime tags (ISO format) using canonical timestamp
        datetime_tags = build_datetime_tags(media_data.get("canonical_timestamp"))

        # Build GPS data
        gps: Optional[GPSData] = None
        gps_data = media_data.get("gps", {})
        latitude = gps_data.get("latitude", 0.0)
        longitude = gps_data.get("longitude", 0.0)
        altitude = gps_data.get("altitude", 0.0)

        if latitude != 0.0 or longitude != 0.0:
            gps = GPSData(
                latitude=float(latitude),
                longitude=float(longitude),
                altitude=float(altitude) if altitude != 0.0 else None,
            )

        # Build description using unified format
        entry = SourceEntry(
            processor=PLATFORM_GOOGLE,
            username=export_username,
            service=SERVICE_PHOTOS,
        )
        default_description = build_description(entry)

        requests.append(
            MetadataWriteRequest(
                file_path=file_path,
                arg_preamble=PREAMBLE_WITH_IGNORE_ERRORS,
                datetime_tags=datetime_tags,
                gps=gps,
                description=DescriptionWriteSpec(
                    default_description=default_description,
                ),
                processor_name="google_photos",
                content_hash=content_hash,
                original_filename=original_filename,
            )
        )

    return requests


def process_logic(
    input_dir,
    output_dir="final_googlephotos",
    threads=None,
    dedup_manifest: Optional[Dict[str, Any]] = None,
) -> bool:
    """Core processing logic for Google Photos exports.

    Expects input_dir to be preprocessed (via memoria.py preprocessing phase
    or by calling GooglePhotosProcessor.preprocess() directly).

    Returns:
        True if processing succeeded, False otherwise.
    """
    # Check for exiftool
    if not GooglePhotosProcessor.check_dependencies():
        return False

    log.processor_start("Google Photos Media Processor")

    # Require preprocessed input
    # Google Photos uses new format (source_path in metadata), so only check for metadata.json
    input_path = Path(input_dir)
    metadata_file = input_path / "metadata.json"
    if not metadata_file.exists():
        logger.error(
            "Input directory is not preprocessed: %s. "
            "Call preprocess() first or run via memoria.py.",
            input_dir,
        )
        return False

    log.already_preprocessed(input_dir)
    return _process_working_directory(input_dir, output_dir, threads, dedup_manifest)


def _process_working_directory(
    working_dir,
    output_dir,
    threads,
    dedup_manifest: Optional[Dict[str, Any]] = None,
) -> bool:
    """Process a working directory (preprocessed export).

    Returns:
        True if processing succeeded, False otherwise.
    """
    # Configuration
    metadata_file = os.path.join(working_dir, "metadata.json")

    # Check for metadata file (should exist after preprocessing or if already preprocessed)
    if not os.path.exists(metadata_file):
        log.file_not_found(metadata_file, "Metadata file")
        return False

    # Load metadata
    log.loading_metadata(metadata_file)
    metadata_json = GooglePhotosProcessor.load_metadata(
        Path(metadata_file), validate=True, require_source_paths=True
    )

    export_info = metadata_json.get("export_info", {})
    media_files = metadata_json.get("media_files", [])

    # Count total media files
    total_media_files = len(media_files)

    log.found_files(total_media_files, "media")

    # Filter out secondary files based on dedup manifest (using hash-based lookup)
    skipped_secondary_files = []
    if dedup_manifest:
        original_count = len(media_files)
        filtered_media_files = []
        for media_data in media_files:
            media_file = media_data.get("filename")
            if media_file:
                source_path = media_data.get("source_path", "")
                content_hash = media_data.get("content_hash")
                if GooglePhotosProcessor.should_skip_for_dedup(
                    dedup_manifest, content_hash, "Google Photos", source_path
                ):
                    skipped_secondary_files.append(source_path)
                else:
                    filtered_media_files.append(media_data)
        media_files = filtered_media_files
        skipped_count = original_count - len(media_files)
        log.skipped_secondary(skipped_count)

    # Extract export username from validated export_info
    export_username = export_info.get("export_username")
    log.export_username(export_username)

    # Initialize failure tracker for this export
    failure_tracker = FailureTracker(
        processor_name="Google Photos",
        export_directory=str(working_dir),
        report_namespace=Path(working_dir).name,
    )

    # Check for no media files (export-level soft-fail)
    if not media_files:
        return GooglePhotosProcessor.finish_without_media(
            "Google Photos",
            Path(output_dir),
            failure_tracker,
            dedup_manifest,
            skipped_secondary_files,
        )

    # Create output directory
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    # Determine number of threads
    num_threads = threads if threads is not None else default_thread_count()
    log.using_threads(num_threads)

    # Pre-generate all output filenames to avoid race conditions
    log.generating_filenames()

    # First pass: find Live Photo pairs, whose still and video share one name
    live_photo_partners = pair_live_photos(media_files)

    # Second pass: Generate filenames using FilenameGenerator
    # Enable content hash suffix for cross-process uniqueness when in dedup mode
    filename_gen = FilenameGenerator(
        "google",
        export_username,
        service="photos",
        include_content_hash=(dedup_manifest is not None),
        output_dir=output_dir,
        compare=listed_sources(media_files),
    )
    live_photo_bases: Dict[int, str] = {}  # id(media_data) -> name from its partner

    processing_tasks = []
    missing_source_path = 0
    missing_examples: list[str] = []

    for media_data in progress_bar(
        media_files,
        PHASE_PROCESS,
        "Preparing tasks",
        total=len(media_files),
    ):
        media_file = media_data.get("filename")

        if not media_file:
            logger.warning("Skipping media file without filename")
            continue

        file_ext = os.path.splitext(media_file)[1].lower()
        content_hash = media_data.get("content_hash")
        canonical_ts = get_canonical_timestamp(
            dedup_manifest, content_hash, media_data.get("capture_timestamp")
        )
        if GooglePhotosProcessor.track_missing_timestamp(
            failure_tracker, media_data.get("source_path") or media_file, canonical_ts
        ):
            continue
        media_data["canonical_timestamp"] = canonical_ts

        base = live_photo_bases.get(id(media_data))
        if base is None:
            partner = live_photo_partners.get(id(media_data))
            extensions = [file_ext]
            sources = [Source(media_data.get("source_path") or "", content_hash)]
            if partner is not None:
                extensions.append(os.path.splitext(partner["filename"])[1].lower())
                sources.append(
                    Source(
                        partner.get("source_path") or "", partner.get("content_hash")
                    )
                )
            base = filename_gen.generate_base(
                canonical_ts, extensions, content_hash=content_hash, sources=sources
            )
            if partner is not None:
                live_photo_bases[id(partner)] = base
        output_filename = f"{base}{file_ext}"

        # Get primary album name for metadata (use first album in list)
        albums_list = media_data.get("albums", [])
        album_name = albums_list[0] if albums_list else "unknown"

        # Get source path from metadata
        full_source_path = media_data.get("source_path")
        if not full_source_path:
            missing_source_path += 1
            if len(missing_examples) < 5:
                missing_examples.append(media_file or "unknown")
            continue
        source_path = os.path.dirname(full_source_path)
        source_file = os.path.basename(full_source_path)

        # content_hash already retrieved above for filename generation

        # Get original filename for XMP:PreservedFileName embedding
        # Prefer original_filename from metadata, fall back to source file basename
        original_filename = media_data.get("original_filename") or source_file

        # Create task for shared worker (include content_hash and original_filename for EXIF)
        processing_tasks.append(
            MediaCopyTask(
                source_path=full_source_path,
                dest_path=os.path.join(output_dir, output_filename),
                info_rest=(
                    media_data,
                    album_name,
                    export_username,
                    content_hash,
                    original_filename,
                ),
                timestamp_str=media_data.get("capture_timestamp"),
            )
        )

    if missing_source_path > 0:
        logger.info(
            "Missing source_path for %d files (e.g. %s)",
            missing_source_path,
            ", ".join(missing_examples),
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
    collected = GooglePhotosProcessor.collect_processing_results(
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
            return info[1] if info else None  # info[1] is media_data

        _, _, exif_rebuilt_count = GooglePhotosProcessor.finalize_files(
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
            processor_name="Google Photos",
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
