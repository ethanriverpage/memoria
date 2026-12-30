"""Run memoria: process exports, upload the results, or both."""

import dataclasses
import logging
import multiprocessing
import os
import threading
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import partial
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from common.config.dependencies import check_immich_cli, print_immich_error
from common.config.runtime import (
    auto_process_count,
    default_thread_count,
    parse_bool_env,
    parse_int_env,
)
from common.dedup.config import is_dedup_enabled
from common.failures.outcomes import Outcomes, recording
from common.output.logging import add_export_log_handler, remove_export_log_handler
from common.runs.accounting import check_exports
from common.runs.check import check_uploaded
from common.runs.copies import clean_up_copies
from common.runs.dedup import run_phased_dedup_processing
from common.runs.events import EventSink, NullEvents, ProcessorEvents, warn
from common.runs.exports import _process_export_worker, process_single_export
from common.runs.options import RunOptions, RunResult
from common.runs.registry import is_known_processor, load_all_processors
from common.runs.remember import remember_uploaded
from common.runs.uploads import (
    Uploader,
    upload_and_tag,
    upload_only_mode,
    upload_worker_thread,
    warn_not_uploaded,
)
from common.upload.immich import verify_auth
from common.upload.new_files import NewFileUploader
from common.upload.platform_tagging import apply_platform_tags_for_upload_target
from common.upload.targets import build_upload_targets
from processors.registry import ProcessorRegistry

logger = logging.getLogger(__name__)


def execute_run(
    options: RunOptions,
    events: Optional[EventSink] = None,
    *,
    registry: Optional[ProcessorRegistry] = None,
) -> RunResult:
    """Do everything a run asks for, and report it as events.

    Problems with the input or with single exports end up in the result. Only
    unexpected errors and Ctrl+C outside of processing are raised.

    Args:
        options: What to do.
        events: Receives the events of the run. Must be picklable if
            options.parallel is set.
        registry: Processors to use, if they are loaded already.

    Returns:
        How the run went.
    """
    events = events or NullEvents()
    uploader = Uploader(events)

    exports, reason = _find_exports(options)
    events.emit(
        "run_started",
        mode=_mode(options),
        exports=[d.name for d in exports],
        parallel=options.parallel,
        dedup=_mode(options) == "process" and is_dedup_enabled(),
        upload=not options.skip_upload and _mode(options) in ("process", "upload_only"),
        processor=options.processor,
    )

    # Stays as it is if an unexpected error is raised below
    result = RunResult(reason="unexpected_error")
    try:
        if registry is None:
            registry = ProcessorRegistry()
            load_all_processors(registry)

        if reason:
            result = RunResult(reason=reason)
        elif options.remember_uploaded:
            result = _compare(remember_uploaded, options.remember_uploaded, options, events)
        elif options.check_uploaded:
            names = options.check_names and Path(options.check_names)
            work = partial(check_uploaded, names_file=names)
            result = _compare(work, options.check_uploaded, options, events)
        elif options.find_copies:
            work = partial(clean_up_copies, expected=options.move_to_trash)
            result = _compare(work, options.find_copies, options, events)
        elif options.processor and not is_known_processor(registry, options.processor):
            result = RunResult(reason="unknown_processor")
        else:
            result = _run(options, exports, registry, events, uploader)
        result.uploads_succeeded = uploader.succeeded
        result.uploads_failed = uploader.failed
        return result
    except KeyboardInterrupt:
        result = RunResult(interrupted=True)
        raise
    except Exception as e:
        # The caller shows the whole error. The log only says where it was, as its text
        # can be anything
        places = [
            f"{Path(frame.filename).name}:{frame.lineno}"
            for frame in reversed(traceback.extract_tb(e.__traceback__))
        ]
        logger.error(
            "Stopped by an unexpected %s in %s", type(e).__name__, ", from ".join(places[:5])
        )
        raise
    finally:
        events.emit(
            "run_finished",
            status=result.status,
            reason=result.reason,
            unit=result.unit,
            succeeded=result.succeeded,
            failed=result.failed,
            uploads_succeeded=uploader.succeeded,
            uploads_failed=uploader.failed,
        )


def _mode(options: RunOptions) -> str:
    if options.remember_uploaded:
        return "remember_uploaded"
    if options.check_uploaded:
        return "check_uploaded"
    if options.find_copies:
        return "find_copies"
    return "upload_only" if options.upload_only else "process"


def _compare(
    work: Callable[..., RunResult], path: str, options: RunOptions, events: EventSink
) -> RunResult:
    """Compare processed output with Immich, with one of the functions for that."""
    url = options.immich_url or os.environ.get("IMMICH_INSTANCE_URL")
    key = options.immich_key or os.environ.get("IMMICH_API_KEY")
    if not url or not key:
        logger.error("Comparing files with Immich needs its URL and API key")
        warn(events, "immich_not_configured")
        return RunResult(unit="file", reason="immich_unavailable")
    threads = options.threads or parse_int_env(os.environ.get("MEMORIA_THREADS"))
    return work(
        Path(path).resolve(),
        url,
        key,
        threads or default_thread_count(),
        events,
    )


def _find_exports(options: RunOptions) -> Tuple[List[Path], Optional[str]]:
    """List the exports to process.

    Returns:
        Tuple of (exports, reason). reason is a short code if the run can't start.
        There are no exports for processed output, which is checked later.
    """
    if _mode(options) != "process":
        return [], None

    if options.originals:
        originals_path = Path(options.originals).resolve()

        if not originals_path.exists():
            logger.error("Originals directory does not exist: %s", originals_path)
            return [], "input_not_found"

        if not originals_path.is_dir():
            logger.error("Originals path is not a directory: %s", originals_path)
            return [], "input_not_a_folder"

        # Get all subdirectories, skip hidden directories
        subdirs = sorted(
            (
                d
                for d in originals_path.iterdir()
                if d.is_dir() and not d.name.startswith(".")
            ),
            key=lambda x: x.name,
        )

        if not subdirs:
            logger.error("No subdirectories found in: %s", originals_path)
            return [], "no_exports_found"

        logger.info(
            "Found %d export(s) to process in: %s", len(subdirs), originals_path
        )
        for subdir in subdirs:
            logger.info("  - %s", subdir.name)
        return subdirs, None

    if not options.input_dir:
        raise ValueError(
            "Set one of input_dir, originals, upload_only, remember_uploaded, "
            "check_uploaded and find_copies"
        )

    input_path = Path(options.input_dir).resolve()

    if not input_path.exists():
        logger.error("Input directory does not exist: %s", input_path)
        return [], "input_not_found"

    if not input_path.is_dir():
        logger.error("Input path is not a directory: %s", input_path)
        return [], "input_not_a_folder"

    return [input_path], None


def _run(
    options: RunOptions,
    dirs_to_process: List[Path],
    registry: ProcessorRegistry,
    events: EventSink,
    uploader: Uploader,
) -> RunResult:
    """Do the work of execute_run() once the exports are known."""
    parallel_enabled = options.parallel

    # Resolve threads: CLI > env > auto
    if options.threads is not None:
        threads = options.threads
    else:
        env_threads = parse_int_env(os.environ.get("MEMORIA_THREADS"))
        if env_threads is not None:
            threads = env_threads
        else:
            threads = default_thread_count(parallel_enabled=parallel_enabled)

    options = dataclasses.replace(options, threads=threads)

    # Resolve parallel_exports (process count): env override > auto
    if parallel_enabled:
        exports_count = len(dirs_to_process)
        env_processes = parse_int_env(os.environ.get("MEMORIA_PROCESSES"))
        if env_processes is not None:
            parallel_exports = min(env_processes, exports_count)
        else:
            # Auto-calculate based on CPU budget and threads
            parallel_exports = auto_process_count(threads, exports_count)
    else:
        parallel_exports = 1

    logger.debug(
        "Concurrency config: threads=%d, parallel_exports=%d, parallel_enabled=%s",
        threads,
        parallel_exports,
        parallel_enabled,
    )

    immich_url = options.immich_url or os.environ.get("IMMICH_INSTANCE_URL")
    immich_key = options.immich_key or os.environ.get("IMMICH_API_KEY")
    immich_concurrency = (
        options.immich_concurrency
        if options.immich_concurrency is not None
        else int(os.environ.get("IMMICH_UPLOAD_CONCURRENCY", "4"))
    )

    # Read skip_hash from environment variable (default to True for speed)
    env_skip_hash = os.environ.get("IMMICH_SKIP_HASH")
    immich_skip_hash = (
        parse_bool_env(env_skip_hash) if env_skip_hash is not None else True
    )

    # Read temp_dir from environment variable
    temp_dir = os.environ.get("PREPROCESSING_DIR", "../pre")

    # Read consolidation mode from environment variable (defaults to True)
    env_consolidate = os.environ.get("CONSOLIDATE_EXPORTS")
    consolidate_exports = parse_bool_env(env_consolidate) if env_consolidate else True

    # Preflight Immich availability when uploads are enabled
    immich_enabled = not options.skip_upload
    if immich_enabled:
        # Only check for Immich if credentials are configured
        if not immich_url or not immich_key:
            # Silently disable Immich if env vars not set (not an error condition)
            immich_enabled = False
            warn(events, "immich_not_configured")
        elif not check_immich_cli():
            # Only error if user has configured Immich but CLI is missing
            print_immich_error()
            logger.warning(
                "Continuing without upload (use --skip-upload to hide this message)."
            )
            immich_enabled = False
            warn(events, "immich_cli_missing")
        elif not verify_auth(immich_url, immich_key):
            logger.warning(
                "Immich authentication failed (server-info). Skipping upload."
            )
            immich_enabled = False
            warn(events, "immich_auth_failed")

    # Determine if platform tagging is enabled
    # CLI takes precedence, then env var, then default (on if Immich is enabled)
    if options.immich_tag_platforms is not None:
        immich_tag_platforms = options.immich_tag_platforms
    else:
        env_tag = os.environ.get("IMMICH_TAG_PLATFORMS")
        if env_tag is not None:
            immich_tag_platforms = parse_bool_env(env_tag)
        else:
            immich_tag_platforms = immich_enabled

    if immich_enabled and options.skip_uploaded:
        assert immich_url is not None and immich_key is not None
        uploader.new_files = NewFileUploader(immich_url, immich_key, threads)

    # Handle upload-only mode
    if options.upload_only:
        if not immich_enabled:
            logger.error("Upload-only mode requires valid Immich configuration")
            return RunResult(unit="upload", reason="immich_unavailable")

        upload_path = Path(options.upload_only).resolve()

        # Type guard: immich_enabled is True only if these are set
        assert immich_url is not None and immich_key is not None

        return upload_only_mode(
            upload_path,
            immich_url,
            immich_key,
            immich_concurrency,
            immich_skip_hash,
            immich_tag_platforms,
            uploader,
        )

    # Process all directories
    total_exports_success = 0
    total_exports_failed = 0
    export_results = []

    # Resolve output base path once to avoid redundant Path operations
    output_base_str = options.output if options.output else None
    output_base = Path(options.output) if options.output else None

    # Handle cross-processor deduplication mode
    if is_dedup_enabled() and len(dirs_to_process) >= 1:
        logger.info(
            "Cross-processor deduplication enabled (CROSS_PROCESSOR_DEDUP=true)"
        )

        success_count, failed_count, results, upload_targets = (
            run_phased_dedup_processing(
                dirs_to_process,
                registry,
                dataclasses.replace(options, skip_upload=not immich_enabled),
                temp_dir,
                options.log_file,
                options.run_id,
                threads=threads,
                parallel_enabled=parallel_enabled,
                parallel_exports=parallel_exports,
                events=events,
            )
        )

        # Handle uploads if enabled
        if immich_enabled and options.output and upload_targets:
            logger.info("Uploading processed files...")
            logger.info("Found %d upload target(s):", len(upload_targets))
            for up_path, album_name, proc_name, _manifest in upload_targets:
                logger.info("  - %s -> %s", proc_name, album_name)

            for up_path, album_name, proc_name, manifest_path_str in upload_targets:
                try:
                    rc = uploader.upload(
                        path=up_path,
                        album=album_name,
                        processor=proc_name,
                        url=immich_url,
                        key=immich_key,
                        skip_hash=immich_skip_hash,
                        concurrency=immich_concurrency,
                        include_hidden=False,
                        recursive=True,
                    )
                    if rc == 0:
                        logger.info("  %s -> %s: completed", proc_name, album_name)
                        # Apply platform tags if enabled
                        if immich_tag_platforms:
                            try:
                                tag_results = apply_platform_tags_for_upload_target(
                                    upload_path=up_path,
                                    album_name=album_name,
                                    dedup_manifest_path=manifest_path_str,
                                    immich_url=immich_url,
                                    immich_key=immich_key,
                                    **uploader.tagging_options(),
                                )
                                if tag_results:
                                    for platform, count in tag_results.items():
                                        logger.info(
                                            "    Tagged %d assets with %s",
                                            count,
                                            platform,
                                        )
                            except Exception as e:
                                logger.warning("    Platform tagging failed: %s", e)
                                warn(events, "tagging_failed", album=album_name)
                    else:
                        logger.warning(
                            "  %s -> %s: completed with issues (rc=%d)",
                            proc_name,
                            album_name,
                            rc,
                        )
                except Exception as e:
                    logger.error(
                        "  Upload failed for %s -> %s: %s", proc_name, album_name, e
                    )
        elif immich_enabled and options.output:
            logger.info("No upload targets found.")
            warn(events, "no_upload_targets")

        return RunResult(
            succeeded=success_count,
            failed=failed_count,
            unit="processor",
            results=results,
        )

    # Handle consolidation mode
    consolidated_paths = set()
    if consolidate_exports and len(dirs_to_process) > 1:
        consolidation_groups = registry.group_for_consolidation(dirs_to_process)

        # Filter to specified processor if --processor is used
        if options.processor:
            target_name = options.processor.lower()
            consolidation_groups = {
                p: paths
                for p, paths in consolidation_groups.items()
                if p.get_name().lower() == target_name
            }

        for processor, paths in consolidation_groups.items():
            separator = "=" * 70
            logger.info(separator)
            logger.info(
                "Consolidating %d %s exports...", len(paths), processor.get_name()
            )
            logger.info(separator)
            for p in paths:
                logger.info("  - %s", p.name)

            # Determine output directory for consolidated export
            if output_base:
                if options.processor:
                    # Single processor specified - use output directory directly
                    consolidated_output = str(output_base)
                else:
                    # Multiple processors possible - add suffix to distinguish
                    consolidated_output = str(
                        output_base
                        / f"{processor.get_name().lower().replace(' ', '_')}_consolidated"
                    )
            else:
                consolidated_output = None

            processor_events = ProcessorEvents(
                events, processor.get_name(), exports=[p.name for p in paths]
            )
            processor_events.start()
            success = False
            try:
                with processor_events.activity(), recording(Outcomes()) as outcomes:
                    success = processor.process_consolidated(
                        [str(p) for p in paths],
                        consolidated_output,
                        threads=threads,
                        temp_dir=temp_dir,
                    )
                processor_events.finish("succeeded" if success else "failed")

                if success:
                    consolidated_paths.update(paths)
                    if not options.processor:
                        check_exports(
                            paths,
                            [processor],
                            outcomes,
                            output_base_str,
                            events,
                            failed=False,
                            folder=(
                                Path(consolidated_output)
                                if consolidated_output
                                else None
                            ),
                        )
                    total_exports_success += 1
                    export_results.append(
                        (f"{processor.get_name()} (consolidated)", "SUCCESS")
                    )
                else:
                    total_exports_failed += 1
                    export_results.append(
                        (f"{processor.get_name()} (consolidated)", "FAILED")
                    )
                    # The exports are processed one by one instead
                    warn(
                        events,
                        "consolidation_failed",
                        processor=processor.get_name(),
                        exports=[p.name for p in paths],
                    )
            except Exception as e:
                logger.error("Consolidation failed for %s: %s", processor.get_name(), e)
                total_exports_failed += 1
                export_results.append(
                    (f"{processor.get_name()} (consolidated)", "ERROR")
                )
                processor_events.finish("failed")
                warn(
                    events,
                    "consolidation_failed",
                    processor=processor.get_name(),
                    exports=[p.name for p in paths],
                )

            if success and immich_enabled and not consolidated_output:
                warn_not_uploaded(
                    events,
                    None,
                    processor=processor.get_name(),
                    exports=[p.name for p in paths],
                )
            elif success and immich_enabled:
                # The files of all exports are in one folder and carry the name of the
                # first export, so they go to its album
                logger.info("Starting Immich uploads:")
                for up_path, album_name in build_upload_targets(
                    processor,
                    str(paths[0]),
                    str(
                        Path(consolidated_output) / processor.get_output_subdirectory()
                    ),
                ):
                    upload_and_tag(
                        uploader,
                        path=up_path,
                        album=album_name,
                        processor=processor.get_name(),
                        url=immich_url,
                        key=immich_key,
                        concurrency=immich_concurrency,
                        skip_hash=immich_skip_hash,
                        tag_platforms=immich_tag_platforms,
                    )

        # Remove consolidated exports from normal processing
        dirs_to_process = [d for d in dirs_to_process if d not in consolidated_paths]

    interrupted = False
    try:
        if parallel_exports > 1 and len(dirs_to_process) > 1:
            # ============== PARALLEL PROCESSING MODE ==============
            logger.info(
                "Processing %d exports in parallel (%d at a time)...",
                len(dirs_to_process),
                parallel_exports,
            )

            # Create upload queue and start upload worker thread if Immich is enabled
            upload_queue = None
            upload_thread = None
            stop_event = threading.Event()
            manager = None

            if immich_enabled:
                # Use multiprocessing Manager for a queue that can be shared across processes
                manager = multiprocessing.Manager()
                upload_queue = manager.Queue()
                upload_thread = threading.Thread(
                    target=upload_worker_thread,
                    args=(
                        upload_queue,
                        immich_url,
                        immich_key,
                        immich_concurrency,
                        immich_skip_hash,
                        stop_event,
                        immich_tag_platforms,
                        uploader,
                    ),
                    daemon=True,
                )
                upload_thread.start()
                logger.info(
                    "Upload worker started - uploads will be processed sequentially as exports complete"
                )

            # Use ProcessPoolExecutor for parallel processing
            with ProcessPoolExecutor(max_workers=parallel_exports) as executor:
                # Submit all export processing jobs
                future_to_export = {}
                for idx, export_dir in enumerate(dirs_to_process, 1):
                    future = executor.submit(
                        _process_export_worker,
                        export_dir,
                        output_base_str,
                        options.verbosity,
                        threads,
                        immich_enabled,
                        immich_url,
                        immich_key,
                        immich_concurrency,
                        immich_skip_hash,
                        temp_dir,
                        idx,
                        len(dirs_to_process),
                        upload_queue,  # Pass the upload queue
                        options.processor,  # Pass the processor filter
                        immich_tag_platforms,  # Pass platform tagging flag
                        events,
                    )
                    future_to_export[future] = (idx, export_dir)

                # Process completed exports as they finish
                for future in as_completed(future_to_export):
                    idx, export_dir = future_to_export[future]
                    try:
                        export_name, _success_count, failed_count = future.result()

                        if failed_count == 0:
                            total_exports_success += 1
                            export_results.append((export_name, "SUCCESS"))
                        else:
                            total_exports_failed += 1
                            export_results.append((export_name, "FAILED"))

                    except KeyboardInterrupt:
                        logger.warning("Processing interrupted by user")
                        total_exports_failed += 1
                        export_results.append((export_dir.name, "INTERRUPTED"))
                        # Cancel remaining futures
                        for f in future_to_export:
                            f.cancel()
                        raise
                    except Exception as e:
                        logger.error(
                            "Export %s failed with exception: %s", export_dir.name, e
                        )
                        total_exports_failed += 1
                        export_results.append((export_dir.name, "ERROR"))
                        warn(events, "export_failed", export=export_dir.name)

            # Wait for upload queue to finish if it exists
            if upload_queue is not None:
                logger.info(
                    "All processing complete. Waiting for remaining uploads to finish..."
                )
                upload_queue.put((None, None))  # Sentinel to stop upload worker
                if upload_thread:
                    upload_thread.join(timeout=3600)  # Wait up to 1 hour for uploads
                    if upload_thread.is_alive():
                        warn(events, "uploads_unfinished")
                logger.info("All uploads complete.")

            # Clean up the manager
            if manager is not None:
                manager.shutdown()
        else:
            # ============== SEQUENTIAL PROCESSING MODE ==============
            # Exports of the same account share an output folder
            unique_names = len(dirs_to_process) > 1

            for export_idx, export_dir in enumerate(dirs_to_process, 1):
                # Set up per-export logging
                export_log_handler = add_export_log_handler(
                    export_dir.name, enabled=options.verbosity > 0
                )

                try:
                    # Process this export
                    try:
                        success_count, failed_count, _results, _upload_tasks = (
                            process_single_export(
                                export_dir,
                                registry,
                                options,
                                immich_enabled,
                                immich_url,
                                immich_key,
                                immich_concurrency,
                                immich_skip_hash,
                                temp_dir,
                                tag_platforms=immich_tag_platforms,
                                unique_names=unique_names,
                                events=events,
                                uploader=uploader,
                            )
                        )

                        if failed_count == 0:
                            total_exports_success += 1
                            export_results.append((export_dir.name, "SUCCESS"))
                        else:
                            total_exports_failed += 1
                            export_results.append((export_dir.name, "FAILED"))

                    except KeyboardInterrupt:
                        total_exports_failed += 1
                        export_results.append((export_dir.name, "INTERRUPTED"))
                        raise  # Stop processing remaining exports

                finally:
                    # Clean up per-export log handler
                    if export_log_handler:
                        remove_export_log_handler(export_log_handler)

    except KeyboardInterrupt:
        logger.warning("Processing interrupted by user")
        interrupted = True

    # Overall summary for multi-export mode
    if len(dirs_to_process) > 1:
        mega_separator = "#" * 70
        logger.info(mega_separator)
        logger.info("OVERALL SUMMARY")
        logger.info(mega_separator)

        for export_name, status in export_results:
            logger.info("  %-15s %s", status, export_name)

        logger.info(
            "Total: %d succeeded, %d failed out of %d export(s)",
            total_exports_success,
            total_exports_failed,
            len(dirs_to_process),
        )
        logger.info(mega_separator)

    return RunResult(
        succeeded=total_exports_success,
        failed=total_exports_failed,
        results=export_results,
        interrupted=interrupted,
    )
