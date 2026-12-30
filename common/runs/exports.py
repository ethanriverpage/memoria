"""Process one export with every processor that matches it."""

import logging
import re
import shutil
import sys
from pathlib import Path
from time import perf_counter
from typing import Optional

from common.failures.outcomes import Outcomes, recording
from common.config.runtime import should_cleanup_preprocessing
from common.output.logging import add_export_log_handler, remove_export_log_handler
from common.output.paths import build_processor_output_path
from common.processing import prepare_working_dir
from common.runs.accounting import check_exports
from common.runs.events import EventSink, NullEvents, ProcessorEvents, warn
from common.runs.options import RunOptions
from common.runs.registry import REPO_ROOT, load_all_processors
from common.runs.uploads import Uploader, warn_not_uploaded
from common.upload.platform_tagging import apply_platform_tags_for_upload_target
from common.upload.targets import build_upload_targets
from processors.registry import ProcessorRegistry

logger = logging.getLogger(__name__)


_EXPORT_NAME_PATTERN = re.compile(
    r"^[a-z0-9]+[-_][a-z0-9_]+-\d{8}(?:[-_].+)?$", re.IGNORECASE
)


def _short_dir_path(path: Path) -> str:
    """Shorten a directory path for logs while keeping export context."""
    parts = list(path.parts)

    # Prefer anchoring on an export directory name if present.
    export_idx = None
    for i, part in enumerate(parts):
        if _EXPORT_NAME_PATTERN.match(part):
            export_idx = i
            break

    # If this isn't under an export dir (e.g., processed output paths), keep a
    # small tail so logs still show enough context to be useful.
    if export_idx is None:
        if len(parts) <= 3:
            return str(path)
        return ".../" + "/".join(parts[-3:])

    tail = parts[export_idx + 1 :]
    if not tail:
        return parts[export_idx]

    # Keep the end of the path so users can differentiate nested dirs.
    if len(tail) <= 2:
        return f"{parts[export_idx]}/" + "/".join(tail)

    return f"{parts[export_idx]}/.../" + "/".join(tail[-2:])


def _log_processor_start(
    *,
    export_dir: Path,
    processor_name: str,
    idx: int | None,
    total: int | None,
    input_dir: Path,
    working_dir: Path | None,
    output_dir: str | None,
) -> None:
    line = "=" * 78
    header = (
        f"PROCESSOR START [{idx}/{total}] {processor_name}"
        if idx is not None and total is not None
        else f"PROCESSOR START {processor_name}"
    )

    logger.info("")
    logger.info(line)
    logger.info(header)
    logger.info("Export: %s", export_dir.name)
    logger.info("Input:  %s", _short_dir_path(input_dir))
    if working_dir is not None and working_dir != input_dir:
        logger.info("Work:   %s", _short_dir_path(working_dir))
    if output_dir:
        logger.info("Output: %s", _short_dir_path(Path(output_dir)))
    logger.info(line)


def _log_processor_end(
    *,
    processor_name: str,
    idx: int | None,
    total: int | None,
    status: str,
    elapsed_s: float,
) -> None:
    line = "=" * 78
    header = (
        f"PROCESSOR END   [{idx}/{total}] {processor_name} | {status} | {elapsed_s:.1f}s"
        if idx is not None and total is not None
        else f"PROCESSOR END   {processor_name} | {status} | {elapsed_s:.1f}s"
    )

    logger.info(line)
    logger.info(header)
    logger.info(line)
    logger.info("")


def show_supported_formats() -> None:
    """Display all supported export formats"""
    logger.info("Supported formats (can match multiple per export):")
    logger.info("  Google Services (can match multiple):")
    logger.info("    - Google Photos: Google Photos/ directory with album folders")
    logger.info("    - Google Chat: Google Chat/Groups/ and Google Chat/Users/")
    logger.info("    - Google Voice: Voice/Calls/ with HTML files")
    logger.info("  Snapchat:")
    logger.info("    - Snapchat (Unified): memories/ and messages/ subdirectories")
    logger.info("    - Snapchat Memories: media/, overlays/, metadata.json")
    logger.info("    - Snapchat Messages: json/ with chat_history.json")
    logger.info("  Instagram (can match multiple):")
    logger.info("    - Instagram Messages: your_instagram_activity/messages/inbox/")
    logger.info(
        "    - Instagram Public Media: media/posts/, media/archived_posts/, or "
        "Instaloader format (YYYY-MM-DD_HH-MM-SS_UTC.* files)"
    )
    logger.info("Examples:")
    logger.info("  google-username-20250526/     -> Google Photos + Chat + Voice")
    logger.info("  instagram-username-20251007/  -> Instagram Messages + Public Media")
    logger.info("  snapchat-username-20251007/   -> Snapchat Memories")
    logger.info("  snapmsgs-username-20251017/   -> Snapchat Messages")


def process_single_export(
    input_path: Path,
    registry: ProcessorRegistry,
    options: RunOptions,
    immich_enabled: bool,
    immich_url: Optional[str],
    immich_key: Optional[str],
    immich_concurrency: int,
    immich_skip_hash: bool,
    temp_dir: str,
    upload_queue=None,
    tag_platforms: bool = True,
    dedup_manifest_path: Optional[str] = None,
    unique_names: bool = False,
    events: Optional[EventSink] = None,
    uploader: Optional[Uploader] = None,
) -> tuple[int, int, list, list]:
    """Process a single export directory

    Args:
        input_path: Path to the export directory
        registry: ProcessorRegistry instance
        options: Options of the run (threads, processor filter and output path)
        immich_enabled: Whether Immich uploads are enabled
        immich_url: Immich server URL
        immich_key: Immich API key
        immich_concurrency: Number of concurrent uploads
        immich_skip_hash: Whether to skip hash checking
        temp_dir: Directory for temporary preprocessing files
        upload_queue: Optional multiprocessing queue to collect upload tasks
        tag_platforms: Whether to apply platform tags after upload
        dedup_manifest_path: Optional path to dedup manifest for tagging
        unique_names: Add a content hash to filenames, for when several exports may
            write to the same output folder
        events: Receives the events of this export
        uploader: Reports and counts the uploads

    Returns:
        Tuple of (success_count, failed_count, results, upload_tasks)
        results is a list of processing result dicts
        upload_tasks is a list of (up_path, album_name, processor_name, manifest_path) tuples
    """
    events = events or NullEvents()
    uploader = uploader or Uploader(events)
    events.emit("export_started", export=input_path.name)

    # Detect ALL matching processors
    logger.info("Analyzing: %s", input_path)

    matching_processors = registry.detect_all(input_path)

    # Filter to specified processor if --processor is used
    processor_filter = options.processor
    if processor_filter:
        matching_processors = [
            p
            for p in matching_processors
            if p.get_name().lower() == processor_filter.lower()
        ]

    if not matching_processors:
        if processor_filter:
            # Specified processor not found in this export - warning, not error
            logger.warning("No %s exports found in: %s", processor_filter, input_path)
            warn(
                events,
                "processor_not_in_export",
                export=input_path.name,
                processor=processor_filter,
            )
            return 0, 0, [], []
        else:
            # No processors matched at all - this is an error
            logger.error("No processors matched input directory: %s", input_path)
            warn(events, "no_processor_matched", export=input_path.name)
            show_supported_formats()
            logger.info("Run with --list-processors to see all available processors.")
            return 0, 1, [], []

    # Show detected processors
    logger.info("Detected %d processor(s):", len(matching_processors))
    for processor in matching_processors:
        logger.info("  - %s", processor.get_name())

    if options.output:
        logger.info("Output base directory: %s", options.output)
        # Ensure base output directory exists
        try:
            Path(options.output).mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.error(
                "Failed to create output base directory '%s': %s", options.output, e
            )
            warn(events, "output_not_writable", export=input_path.name)
            return 0, 1, [], []

    # Run ALL matching processors
    success_count = 0
    failed_count = 0
    results = []
    upload_tasks = []  # Collect upload tasks if queuing
    outcomes = Outcomes()  # What became of each file
    unpacked = []  # Working folders that are needed until the end

    for idx, processor in enumerate(matching_processors, 1):
        processor_name = processor.get_name()
        # Determine output directory using Platform/User structure
        if options.output:
            output_dir = build_processor_output_path(
                processor.get_output_info(),
                str(input_path),
                options.output,
            )
        else:
            output_dir = None

        _log_processor_start(
            export_dir=input_path,
            processor_name=processor_name,
            idx=idx,
            total=len(matching_processors),
            input_dir=input_path,
            working_dir=None,
            output_dir=output_dir,
        )

        processor_events = ProcessorEvents(events, processor_name, input_path.name)
        processor_events.start()
        started = perf_counter()
        status = "ERROR"
        try:
            # Prepare kwargs for processor
            kwargs = {}
            if options.threads:
                kwargs["threads"] = options.threads

            # Pass temp_dir to processors
            kwargs["temp_dir"] = temp_dir

            if unique_names:
                # An empty manifest turns on content hashes in filenames but
                # skips nothing
                kwargs["dedup_manifest"] = {}

            # Raw exports have to be preprocessed first
            with processor_events.activity(), recording(outcomes):
                working_dir, created = prepare_working_dir(
                    processor, input_path, options.threads
                )
                try:
                    success = processor.process(str(working_dir), output_dir, **kwargs)
                finally:
                    if created and (working_dir / "unpacked").is_dir():
                        unpacked.append(working_dir)
                    elif created and should_cleanup_preprocessing():
                        shutil.rmtree(working_dir, ignore_errors=True)
            processor_events.finish("succeeded" if success else "failed")

            if success:
                success_count += 1
                status = "SUCCESS"
                logger.info("%s: %s completed successfully", status, processor_name)

                # Compute effective output directory for uploads
                # This is the Platform/User path plus service subdirectory
                output_info = processor.get_output_info()
                if output_dir and output_info.service:
                    effective_output = str(Path(output_dir) / output_info.service)
                else:
                    effective_output = output_dir

                if immich_enabled and not effective_output:
                    warn_not_uploaded(
                        events,
                        None,
                        export=input_path.name,
                        processor=processor_name,
                    )

                # Upload to Immich if enabled
                if immich_enabled and effective_output:
                    targets = build_upload_targets(
                        processor, str(input_path), effective_output
                    )
                    if not targets:
                        logger.info("No upload targets derived for this processor.")
                        warn_not_uploaded(
                            events,
                            effective_output,
                            export=input_path.name,
                            processor=processor_name,
                        )
                    else:
                        if upload_queue is not None:
                            # Queue uploads for the upload worker thread
                            logger.info(
                                "Queueing %d upload(s) for sequential processing...",
                                len(targets),
                            )
                            for up_path, album_name in targets:
                                upload_tasks.append(
                                    (up_path, album_name, processor.get_name(), dedup_manifest_path)
                                )
                        else:
                            # Upload immediately (sequential mode)
                            logger.info("Starting Immich uploads:")
                            for up_path, album_name in targets:
                                try:
                                    rc = uploader.upload(
                                        path=up_path,
                                        album=album_name,
                                        processor=processor_name,
                                        url=immich_url,
                                        key=immich_key,
                                        skip_hash=immich_skip_hash,
                                        concurrency=immich_concurrency,
                                        include_hidden=False,
                                        recursive=True,
                                    )
                                    if rc == 0:
                                        logger.info(
                                            "  %s -> %s from %s",
                                            processor.get_name(),
                                            album_name,
                                            up_path,
                                        )
                                        # Apply platform tags if enabled
                                        if tag_platforms:
                                            try:
                                                tag_results = (
                                                    apply_platform_tags_for_upload_target(
                                                        upload_path=up_path,
                                                        album_name=album_name,
                                                        dedup_manifest_path=dedup_manifest_path,
                                                        immich_url=immich_url,
                                                        immich_key=immich_key,
                                                        **uploader.tagging_options(),
                                                    )
                                                )
                                                if tag_results:
                                                    for plat, cnt in tag_results.items():
                                                        logger.info(
                                                            "    Tagged %d assets with %s",
                                                            cnt,
                                                            plat,
                                                        )
                                            except Exception as e:
                                                logger.warning(
                                                    "    Platform tagging failed: %s", e
                                                )
                                                warn(
                                                    events,
                                                    "tagging_failed",
                                                    album=album_name,
                                                )
                                    else:
                                        logger.warning(
                                            "  %s -> %s from %s (rc=%d)",
                                            processor.get_name(),
                                            album_name,
                                            up_path,
                                            rc,
                                        )
                                except Exception as e:
                                    logger.error(
                                        "  Upload failed for %s -> %s: %s",
                                        up_path,
                                        album_name,
                                        e,
                                    )
            else:
                failed_count += 1
                status = "FAILED"
                logger.error("%s: %s failed", status, processor_name)

            results.append((processor.get_name(), status))

        except KeyboardInterrupt:
            logger.warning("Interrupted by user")
            failed_count += 1
            results.append((processor.get_name(), "INTERRUPTED"))
            processor_events.finish("interrupted")
            raise  # Re-raise to stop processing other exports
        except Exception as e:
            failed_count += 1
            status = f"ERROR: {e}"
            logger.error("%s failed with exception: %s", processor_name, e)
            results.append((processor.get_name(), "ERROR"))
            processor_events.finish("failed")
        finally:
            _log_processor_end(
                processor_name=processor_name,
                idx=idx,
                total=len(matching_processors),
                status=status,
                elapsed_s=perf_counter() - started,
            )

    # A single processor can't know about the files of the others
    if not processor_filter:
        check_exports(
            [input_path],
            matching_processors,
            outcomes,
            options.output,
            events,
            failed=failed_count > 0,
        )
    if should_cleanup_preprocessing():
        for working_dir in unpacked:
            shutil.rmtree(working_dir, ignore_errors=True)

    # Summary
    separator = "=" * 70
    logger.info(separator)
    logger.info("SUMMARY")
    logger.info(separator)

    for processor_name, status in results:
        logger.info("  %-15s %s", status, processor_name)

    logger.info(
        "Total: %d succeeded, %d failed out of %d",
        success_count,
        failed_count,
        len(matching_processors),
    )
    logger.info(separator)

    # If uploads were queued, add them to the queue
    if upload_queue is not None and upload_tasks:
        logger.info(
            "Adding %d upload(s) to queue for %s...", len(upload_tasks), input_path.name
        )
        upload_queue.put((input_path.name, upload_tasks))

    return success_count, failed_count, results, upload_tasks


def _process_export_worker(
    export_dir: Path,
    output_base: str | None,
    verbosity: int,
    threads: int,
    immich_enabled: bool,
    immich_url: str | None,
    immich_key: str | None,
    immich_concurrency: int,
    immich_skip_hash: bool,
    temp_dir: str,
    _export_idx: int,
    total_exports: int,
    upload_queue=None,
    processor_filter: str | None = None,
    tag_platforms: bool = True,
    events: Optional[EventSink] = None,
) -> tuple[str, int, int]:
    """Worker function for parallel processing of exports

    This function is designed to be pickled for multiprocessing.
    It recreates the necessary objects internally.

    Args:
        export_dir: Path to the export directory
        output_base: Base output directory (or None)
        verbosity: Console/file verbosity level (-v/-vv)
        threads: Number of threads for internal processing
        immich_enabled: Whether Immich uploads are enabled
        immich_url: Immich server URL
        immich_key: Immich API key
        immich_concurrency: Number of concurrent uploads
        immich_skip_hash: Whether to skip hash checking
        temp_dir: Directory for temporary preprocessing files
        _export_idx: Index of this export (for display)
        total_exports: Total number of exports being processed
        upload_queue: Optional multiprocessing queue to collect upload tasks
        processor_filter: Optional processor name to filter to (case-insensitive)
        tag_platforms: Whether to apply platform tags after upload
        events: Receives the events of this export

    Returns:
        Tuple of (export_name, success_count, failed_count)
    """
    # Recreate registry and load processors
    # Note: sys.path modification needed for pickled worker processes
    sys.path.insert(0, str(REPO_ROOT))
    registry = ProcessorRegistry()
    load_all_processors(registry)

    # Set up per-export logging
    export_log_handler = add_export_log_handler(export_dir.name, enabled=verbosity > 0)

    try:
        # Adjust output path for multi-export mode
        if output_base and total_exports > 1:
            output_base = str(Path(output_base) / export_dir.name)
        options = RunOptions(
            output=output_base, threads=threads, processor=processor_filter
        )

        # Process the export
        success_count, failed_count, _results, _upload_tasks = process_single_export(
            export_dir,
            registry,
            options,
            immich_enabled,
            immich_url,
            immich_key,
            immich_concurrency,
            immich_skip_hash,
            temp_dir,
            upload_queue=upload_queue,
            tag_platforms=tag_platforms,
            events=events,
        )

        return export_dir.name, success_count, failed_count

    finally:
        # Clean up per-export log handler
        if export_log_handler:
            remove_export_log_handler(export_log_handler)
