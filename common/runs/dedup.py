"""Process exports with duplicates across processors removed."""

import logging
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from time import perf_counter
from typing import Optional

from common.dedup.config import get_dedup_config
from common.dedup.database import HashDatabase
from common.dedup.service import DeduplicationService, save_manifest
from common.failures.outcomes import Outcomes, recording
from common.output.console import console, phase_header, section_header
from common.output.paths import build_processor_output_path
from common.processing import cleanup_preprocessing_cache, prepare_working_dir
from common.runs.accounting import check_exports
from common.runs.events import (
    EventSink,
    NullEvents,
    ProcessorEvents,
    report_activity,
    warn,
)
from common.runs.exports import _log_processor_end, _log_processor_start
from common.runs.options import RunOptions
from common.runs.registry import load_all_processors
from common.runs.uploads import warn_not_uploaded
from common.upload.targets import build_upload_targets
from processors.registry import ProcessorRegistry

logger = logging.getLogger(__name__)


def _process_export_worker_dedup(
    export_dir_str: str,
    threads: int,
    log_file: Optional[str],
    manifest_path_str: str,
    output_base_str: Optional[str],
    temp_dir: str,
    processor_filter: Optional[str] = None,
    events: Optional[EventSink] = None,
    upload: bool = False,
) -> tuple[
    str,
    int,
    int,
    list[tuple[str, str]],
    list[tuple[str, str, str, str | None]],
    Outcomes,
]:
    """Process a single export directory in dedup mode (multiprocessing worker).

    This function is designed to be called by ProcessPoolExecutor for parallel
    Phase 3 processing. It re-creates the ProcessorRegistry in the worker process
    since registry instances cannot be pickled across process boundaries.

    Args:
        export_dir_str: Path to the export directory as a string.
        threads: Number of threads for within-export concurrency.
        log_file: Path to log file for worker output, or None.
        manifest_path_str: Path to the dedup manifest JSON file.
        output_base_str: Base output directory, or None if no output.
        temp_dir: Directory for temporary files.
        processor_filter: Optional processor name to filter to (case-insensitive).
        events: Receives the events of this export.
        upload: Whether the files are uploaded afterwards.

    Returns:
        Tuple of:
            - export_dir_str: The export directory path
            - success_count: Number of processors that succeeded
            - failed_count: Number of processors that failed
            - results: List of (processor_path, status) tuples
            - upload_targets: List of (path, album, processor_name, manifest_path) tuples
            - outcomes: What became of each file
    """
    import json as json_module

    from processors.registry import ProcessorRegistry
    from common.output.logging import init_worker_logging
    from common.processing.cache import (
        get_preprocessing_cache_path,
        is_preprocessing_cache_valid,
    )
    from common.output.paths import build_processor_output_path
    from common.upload.targets import build_upload_targets

    events = events or NullEvents()

    # Mark as subprocess to disable progress bars and prevent interleaved output
    os.environ["_MEMORIA_SUBPROCESS"] = "1"

    # Initialize logging for this worker process
    init_worker_logging(
        log_filename=log_file,
        app_modules=["processors", "common"],
    )

    export_dir = Path(export_dir_str)

    # Load manifest from file (written by Phase 2)
    manifest_path = Path(manifest_path_str)
    with open(manifest_path, "r") as f:
        manifest = json_module.load(f)

    # Create and populate registry in this worker process
    registry = ProcessorRegistry()
    load_all_processors(registry, quiet=True)

    success_count = 0
    failed_count = 0
    results: list[tuple[str, str]] = []
    upload_targets: list[tuple[str, str, str, str | None]] = []
    outcomes = Outcomes()

    # Detect matching processors
    matching_processors = registry.detect_all(export_dir)

    # Filter to specified processor if --processor is used
    if processor_filter:
        matching_processors = [
            p
            for p in matching_processors
            if p.get_name().lower() == processor_filter.lower()
        ]

    for processor in matching_processors:
        processor_name = processor.get_name()

        # Determine working directory (preprocessed cache or original)
        if processor.needs_preprocessing(str(export_dir)):
            cache_path = get_preprocessing_cache_path(export_dir, processor_name)
            if is_preprocessing_cache_valid(cache_path):
                working_dir = cache_path
            else:
                working_dir = export_dir
        else:
            working_dir = export_dir

        # Determine output directory
        if output_base_str:
            output_dir = build_processor_output_path(
                processor.get_output_info(),
                str(export_dir),
                output_base_str,
            )
        else:
            output_dir = None

        processor_events = ProcessorEvents(events, processor_name, export_dir.name)
        if not processor.supports_dedup():
            processor_events.start()  # The others started in Phase 0

        try:
            with processor_events.activity(), recording(outcomes):
                success = processor.process(
                    str(working_dir),
                    output_dir,
                    dedup_manifest=manifest,
                    threads=threads,
                    temp_dir=temp_dir,
                )
            processor_events.finish("succeeded" if success else "failed")

            if success:
                success_count += 1
                results.append((f"{export_dir.name}/{processor_name}", "SUCCESS"))

                # Collect upload targets for successful processing
                targets = []
                effective_output = None
                if output_dir:
                    output_info = processor.get_output_info()
                    if output_info.service:
                        effective_output = str(Path(output_dir) / output_info.service)
                    else:
                        effective_output = output_dir

                    targets = build_upload_targets(
                        processor, str(export_dir), effective_output
                    )
                    for up_path, album_name in targets:
                        upload_targets.append(
                            (up_path, album_name, processor_name, manifest_path_str)
                        )
                if upload and not targets:
                    warn_not_uploaded(
                        events,
                        effective_output,
                        export=export_dir.name,
                        processor=processor_name,
                    )
            else:
                failed_count += 1
                results.append((f"{export_dir.name}/{processor_name}", "FAILED"))

        except Exception as e:
            logging.error(
                "Process failed for %s (%s): %s", export_dir.name, processor_name, e
            )
            failed_count += 1
            results.append((f"{export_dir.name}/{processor_name}", "ERROR"))
            processor_events.finish("failed")

    return (
        export_dir_str,
        success_count,
        failed_count,
        results,
        upload_targets,
        outcomes,
    )


def _preprocess_worker(
    export_dir_str: str,
    threads: int,
    log_file: Optional[str],
    processor_filter: Optional[str] = None,
    events: Optional[EventSink] = None,
) -> tuple[str, list[tuple[str, str]], int, list[str]]:
    """Preprocess a single export directory (multiprocessing worker).

    This function is designed to be called by ProcessPoolExecutor for parallel
    preprocessing. It re-creates the ProcessorRegistry in the worker process
    since registry instances cannot be pickled across process boundaries.

    Args:
        export_dir_str: Path to the export directory as a string.
        threads: Number of threads for within-export concurrency.
        log_file: Path to log file for worker output, or None.
        processor_filter: Optional processor name to filter to (case-insensitive).
        events: Receives the events of this export.

    Returns:
        Tuple of:
            - export_dir_str: The export directory path
            - preprocessed: List of (processor_name, working_dir_str) tuples
            - preprocess_count: Number of new preprocessings done
            - errors: List of error messages
    """
    from processors.registry import ProcessorRegistry
    from common.output.logging import init_worker_logging

    events = events or NullEvents()

    # Mark as subprocess to disable progress bars and prevent interleaved output
    os.environ["_MEMORIA_SUBPROCESS"] = "1"

    # Initialize logging for this worker process
    init_worker_logging(
        log_filename=log_file,
        app_modules=["processors", "common"],
    )

    export_dir = Path(export_dir_str)

    # Create and populate registry in this worker process
    registry = ProcessorRegistry()
    load_all_processors(registry, quiet=True)

    preprocessed: list[tuple[str, str]] = []  # (processor_name, working_dir)
    preprocess_count = 0
    errors: list[str] = []

    events.emit("export_started", export=export_dir.name)

    # Detect matching processors that support dedup
    matching_processors = registry.detect_all(export_dir)
    dedup_processors = [p for p in matching_processors if p.supports_dedup()]

    # Filter to specified processor if --processor is used
    if processor_filter:
        dedup_processors = [
            p
            for p in dedup_processors
            if p.get_name().lower() == processor_filter.lower()
        ]

    for processor in dedup_processors:
        processor_name = processor.get_name()
        processor_events = ProcessorEvents(events, processor_name, export_dir.name)
        processor_events.start()
        try:
            with processor_events.activity():
                working_dir, created = prepare_working_dir(
                    processor, export_dir, threads
                )
            if working_dir != export_dir:
                preprocessed.append((processor_name, str(working_dir)))
            if created:
                preprocess_count += 1
        except Exception as e:
            errors.append(
                f"Preprocessing error for {export_dir.name} ({processor_name}): {e}"
            )
            warn(
                events,
                "preprocessing_failed",
                export=export_dir.name,
                processor=processor_name,
            )

    return export_dir_str, preprocessed, preprocess_count, errors


def _build_catalog_worker(
    export_dir_str: str,
    threads: int,
    log_file: Optional[str],
    db_path: str,
    run_id: str,
    processor_filter: Optional[str] = None,
    events: Optional[EventSink] = None,
) -> tuple[str, int]:
    """Build catalogs for a single export directory (multiprocessing worker).

    This function is designed to be called by ProcessPoolExecutor for parallel
    catalog building. It re-creates the ProcessorRegistry in the worker process
    since registry instances cannot be pickled across process boundaries.

    Entries are written directly to the database for memory-efficient streaming.
    The catalog_dir is derived deterministically using the preprocessing cache
    path helpers, matching the same logic used in Phase 0 and Phase 3.

    Args:
        export_dir_str: Path to the export directory as a string.
        threads: Number of threads for hashing within this process.
        log_file: Path to log file for worker output, or None.
        db_path: Path to SQLite database for streaming writes.
        run_id: Unique identifier for this processing run.
        processor_filter: Optional processor name to filter to (case-insensitive).
        events: Receives the events of this export.

    Returns:
        Tuple of (export_dir_name, file_count).
    """
    from processors.registry import ProcessorRegistry
    from common.output.logging import init_worker_logging
    from common.processing.cache import (
        get_preprocessing_cache_path,
        is_preprocessing_cache_valid,
    )

    events = events or NullEvents()

    # Mark as subprocess to disable progress bars and prevent interleaved output
    os.environ["_MEMORIA_SUBPROCESS"] = "1"

    # Initialize logging for this worker process
    init_worker_logging(
        log_filename=log_file,
        app_modules=["processors", "common"],
    )

    export_dir = Path(export_dir_str)

    # Create and populate registry in this worker process
    # Use quiet=True to suppress "Loaded X processors" messages from workers
    registry = ProcessorRegistry()
    load_all_processors(registry, quiet=True)

    file_count = 0

    # Initialize database connection for streaming writes
    from common.dedup.database import HashDatabase

    db = HashDatabase(Path(db_path))

    # Detect matching processors that support dedup
    matching_processors = registry.detect_all(export_dir)
    dedup_processors = [p for p in matching_processors if p.supports_dedup()]

    # Filter to specified processor if --processor is used
    if processor_filter:
        dedup_processors = [
            p
            for p in dedup_processors
            if p.get_name().lower() == processor_filter.lower()
        ]

    for processor in dedup_processors:
        try:
            processor_name = processor.get_name()

            # Derive catalog_dir deterministically (same logic as Phase 0/3)
            if processor.needs_preprocessing(str(export_dir)):
                cache_path = get_preprocessing_cache_path(export_dir, processor_name)
                if is_preprocessing_cache_valid(cache_path):
                    catalog_dir = str(cache_path)
                else:
                    catalog_dir = export_dir_str
            else:
                catalog_dir = export_dir_str

            # Stream entries directly to database (never accumulates all in memory)
            batch = []
            with report_activity(
                events, export=export_dir.name, processor=processor_name
            ):
                for entry in processor.build_catalog(catalog_dir, threads=threads):
                    # Ensure _processor is set
                    if "_processor" not in entry:
                        entry["_processor"] = processor_name
                    batch.append(entry)
                    file_count += 1

                    # Write in batches of 100 for efficiency
                    if len(batch) >= 100:
                        db.write_catalog_entries_batch(run_id, export_dir.name, batch)
                        batch = []

            # Write remaining entries
            if batch:
                db.write_catalog_entries_batch(run_id, export_dir.name, batch)

        except Exception as e:
            logging.warning(
                f"Catalog build failed for {processor.get_name()} "
                f"in {export_dir.name}: {e}"
            )
            warn(
                events,
                "catalog_failed",
                export=export_dir.name,
                processor=processor.get_name(),
            )

    return export_dir.name, file_count


def _print_catalog_summary_table(
    catalog_results: list[tuple[str, int, str]], total_files: int
) -> None:
    """Print a Rich summary table of catalog results.

    Args:
        catalog_results: List of (export_name, file_count, status) tuples.
        total_files: Total number of files across all catalogs.
    """
    from rich.table import Table

    table = Table(title="Catalog Results", show_header=True, header_style="bold")
    table.add_column("Export", style="cyan", no_wrap=True)
    table.add_column("Files", justify="right", style="green")
    table.add_column("Status")

    for name, count, status in sorted(catalog_results, key=lambda x: x[0]):
        status_style = "green" if status == "OK" else "yellow" if count == 0 else "red"
        table.add_row(
            name, str(count) if count > 0 else "-", f"[{status_style}]{status}[/]"
        )

    # Add total row
    table.add_section()
    table.add_row("[bold]Total[/bold]", f"[bold]{total_files}[/bold]", "")

    console.print()
    console.print(table)
    console.print()


def run_phased_dedup_processing(
    dirs_to_process: list[Path],
    registry: ProcessorRegistry,
    options: RunOptions,
    temp_dir: str,
    log_file: Optional[Path] = None,
    run_id: str = "",
    *,
    threads: int,
    parallel_enabled: bool,
    parallel_exports: int,
    events: Optional[EventSink] = None,
) -> tuple[int, int, list, list]:
    """Run phased processing with cross-processor deduplication.

    Phase 0: PREPROCESS - Preprocess raw exports to create metadata.json
    Phase 1: CATALOG - Build catalogs from all processors (streaming to DB)
    Phase 2: DEDUP ANALYSIS - Analyze for duplicates (from DB)
    Phase 3: PROCESS - Process with dedup manifest

    Uses streaming architecture to avoid OOM when processing large export
    collections. Catalog entries are written directly to SQLite database
    rather than accumulated in memory.

    Args:
        dirs_to_process: List of export directories
        registry: ProcessorRegistry instance
        options: Options of the run (for processor filter and output path)
        temp_dir: Directory for temporary files
        log_file: Optional path to log file for worker process logging
        run_id: Unique identifier for this processing run
        threads: Number of threads for within-export concurrency
        parallel_enabled: Whether multi-export parallelism is enabled
        parallel_exports: Number of processes for multi-export parallelism
        events: Receives the events of this run

    Returns:
        Tuple of (success_count, failed_count, results_list, upload_targets)
        where upload_targets is a list of (path, album, processor_name, manifest_path) tuples
    """
    events = events or NullEvents()
    config = get_dedup_config()
    phase_header("CROSS-PROCESSOR DEDUPLICATION MODE")
    logger.info("Database: %s", config.database_path)
    logger.info(
        "Perceptual hashing: %s", "enabled" if config.use_perceptual else "disabled"
    )
    logger.info("Perceptual threshold: %s", config.perceptual_threshold)

    # Get processor filter if specified via --processor flag
    processor_filter = options.processor
    if processor_filter:
        logger.info("Processor filter: %s", processor_filter)

    # An export that nothing recognizes is an error, as in normal mode
    unmatched_exports: list[str] = []
    if not processor_filter:
        for export_dir in dirs_to_process:
            if not registry.detect_all(export_dir):
                logger.error("No processors matched input directory: %s", export_dir)
                unmatched_exports.append(export_dir.name)
                warn(events, "no_processor_matched", export=export_dir.name)

    # Initialize database
    db = HashDatabase(config.database_path)

    # Phase 0: Preprocess raw exports
    # This ensures metadata.json exists for all processors before cataloging
    phase_header("PHASE 0: PREPROCESS")

    # Map of (export_dir, processor_name) -> working_dir for preprocessed exports
    preprocessed_dirs: dict[tuple[Path, str], Path] = {}
    preprocess_count = 0
    # Reported only if the run stops early; otherwise Phase 3 reports them
    preprocess_failures: list[str] = []

    if parallel_enabled and len(dirs_to_process) > 1:
        # Parallel preprocessing across exports
        logger.info(
            "Preprocessing exports in parallel (%d processes)...", parallel_exports
        )

        from rich.progress import (
            Progress,
            SpinnerColumn,
            TextColumn,
            BarColumn,
            MofNCompleteColumn,
        )

        with ProcessPoolExecutor(max_workers=parallel_exports) as executor:
            futures = {
                executor.submit(
                    _preprocess_worker,
                    str(export_dir),
                    threads,
                    str(log_file) if log_file else None,
                    processor_filter,
                    events,
                ): export_dir
                for export_dir in dirs_to_process
            }

            with Progress(
                SpinnerColumn(),
                TextColumn("[bold blue]Preprocessing exports..."),
                BarColumn(),
                MofNCompleteColumn(),
                console=console,
                transient=False,
                refresh_per_second=4,
            ) as progress:
                task = progress.add_task("Preprocessing", total=len(futures))
                for future in as_completed(futures):
                    export_dir = futures[future]
                    progress.advance(task)
                    try:
                        (
                            export_dir_str,
                            preprocessed_list,
                            count,
                            errors,
                        ) = future.result()
                        for proc_name, working_dir_str in preprocessed_list:
                            preprocessed_dirs[(Path(export_dir_str), proc_name)] = Path(
                                working_dir_str
                            )
                        preprocess_count += count
                        for err in errors:
                            logger.error(err)
                            preprocess_failures.append(export_dir.name)
                    except Exception as e:
                        logger.error(
                            "Preprocessing failed for %s: %s", export_dir.name, e
                        )
                        preprocess_failures.append(export_dir.name)
                        warn(events, "preprocessing_failed", export=export_dir.name)
    else:
        # Sequential preprocessing
        for export_dir in dirs_to_process:
            events.emit("export_started", export=export_dir.name)

            # Detect matching processors that support dedup
            matching_processors = registry.detect_all(export_dir)
            dedup_processors = [p for p in matching_processors if p.supports_dedup()]

            # Filter to specified processor if --processor is used
            if processor_filter:
                dedup_processors = [
                    p
                    for p in dedup_processors
                    if p.get_name().lower() == processor_filter.lower()
                ]

            for processor in dedup_processors:
                processor_name = processor.get_name()
                processor_events = ProcessorEvents(
                    events, processor_name, export_dir.name
                )
                processor_events.start()
                try:
                    with processor_events.activity():
                        working_dir, created = prepare_working_dir(
                            processor, export_dir, threads
                        )
                    if working_dir != export_dir:
                        preprocessed_dirs[(export_dir, processor_name)] = working_dir
                    if created:
                        preprocess_count += 1
                except Exception as e:
                    logger.error(
                        "Preprocessing error for %s (%s): %s",
                        export_dir.name,
                        processor_name,
                        e,
                    )
                    preprocess_failures.append(f"{export_dir.name}/{processor_name}")
                    warn(
                        events,
                        "preprocessing_failed",
                        export=export_dir.name,
                        processor=processor_name,
                    )

    if preprocess_count > 0:
        logger.info("Preprocessed %d exports", preprocess_count)
    else:
        logger.info("No preprocessing required (all exports already preprocessed)")

    # Phase 1: Build catalogs (streaming to database)
    phase_header("PHASE 1: CATALOG")

    catalog_results = []  # List of (export_name, file_count, status) for summary table
    total_files = 0

    if parallel_enabled and len(dirs_to_process) > 1:
        # Parallel catalog building across exports with streaming to DB
        # Use parallel_exports which is already capped by auto_process_count()
        logger.info(
            "Building catalogs in parallel (%d processes, streaming to DB)...",
            parallel_exports,
        )

        from rich.progress import (
            Progress,
            SpinnerColumn,
            TextColumn,
            BarColumn,
            MofNCompleteColumn,
        )

        with ProcessPoolExecutor(max_workers=parallel_exports) as executor:
            futures = {
                executor.submit(
                    _build_catalog_worker,
                    str(export_dir),
                    threads,
                    str(log_file) if log_file else None,
                    str(config.database_path),  # Pass DB path for streaming
                    run_id,  # Pass run_id for streaming
                    processor_filter,  # Pass processor filter
                    events,
                ): export_dir
                for export_dir in dirs_to_process
            }

            total = len(futures)
            with Progress(
                SpinnerColumn(),
                TextColumn("[bold blue]Cataloging exports..."),
                BarColumn(),
                MofNCompleteColumn(),
                console=console,
                transient=False,
                refresh_per_second=4,
            ) as progress:
                task = progress.add_task("Cataloging", total=total)
                for future in as_completed(futures):
                    export_dir = futures[future]
                    progress.advance(task)
                    try:
                        export_name, file_count = future.result()
                        if file_count > 0:
                            catalog_results.append((export_name, file_count, "OK"))
                            total_files += file_count
                        else:
                            catalog_results.append((export_name, 0, "No processors"))
                    except Exception as e:
                        catalog_results.append((export_dir.name, 0, f"ERROR: {e}"))
                        logger.error("Catalog failed for %s: %s", export_dir.name, e)
                        warn(events, "catalog_failed", export=export_dir.name)
    else:
        # Sequential catalog building with streaming to DB
        for export_dir in dirs_to_process:
            logger.debug("Scanning: %s", export_dir.name)

            # Detect matching processors that support dedup
            matching_processors = registry.detect_all(export_dir)
            dedup_processors = [p for p in matching_processors if p.supports_dedup()]

            # Filter to specified processor if --processor is used
            if processor_filter:
                dedup_processors = [
                    p
                    for p in dedup_processors
                    if p.get_name().lower() == processor_filter.lower()
                ]

            if not dedup_processors:
                catalog_results.append((export_dir.name, 0, "No processors"))
                continue

            export_file_count = 0
            for processor in dedup_processors:
                logger.debug("  Building catalog: %s", processor.get_name())
                processor_name = processor.get_name()
                try:
                    # Use preprocessed directory if available
                    catalog_dir = preprocessed_dirs.get(
                        (export_dir, processor_name), export_dir
                    )

                    # Stream entries directly from generator to database
                    batch = []
                    processor_file_count = 0
                    with report_activity(
                        events, export=export_dir.name, processor=processor_name
                    ):
                        for entry in processor.build_catalog(
                            str(catalog_dir),
                            threads=threads,
                        ):
                            if "_processor" not in entry:
                                entry["_processor"] = processor_name
                            batch.append(entry)
                            export_file_count += 1
                            processor_file_count += 1

                            if len(batch) >= 100:
                                db.write_catalog_entries_batch(
                                    run_id, export_dir.name, batch
                                )
                                batch = []

                    if batch:
                        db.write_catalog_entries_batch(run_id, export_dir.name, batch)

                    logger.debug("    Found %d files", processor_file_count)
                except Exception as e:
                    logger.error("    ERROR: %s", e)
                    warn(
                        events,
                        "catalog_failed",
                        export=export_dir.name,
                        processor=processor_name,
                    )

            if export_file_count > 0:
                catalog_results.append((export_dir.name, export_file_count, "OK"))
                total_files += export_file_count
            else:
                catalog_results.append((export_dir.name, 0, "No files"))

    # Display catalog results summary table
    _print_catalog_summary_table(catalog_results, total_files)

    def check_all(outcomes: Outcomes, failed: set[Path] | None = None) -> None:
        # A single processor can't know about the files of the others
        if processor_filter:
            return
        for export_dir in dirs_to_process:
            matching = registry.detect_all(export_dir)
            if matching:
                check_exports(
                    [export_dir],
                    matching,
                    outcomes,
                    options.output,
                    events,
                    failed=failed is None or export_dir in failed,
                )

    # Exports without usable files still go through Phase 3, which reports why
    if total_files == 0 and not preprocessed_dirs:
        logger.info("No files to process. Exiting.")
        check_all(Outcomes())
        # Clean up empty run
        db.clear_run(run_id)
        cleanup_preprocessing_cache()
        failures = unmatched_exports + preprocess_failures
        return 0, len(failures), [(name, "FAILED") for name in failures], []

    # Phase 2: Deduplication Analysis (from database)
    phase_header("PHASE 2: DEDUP ANALYSIS")

    dedup_service = DeduplicationService(db=db, config=config)
    with report_activity(events, export=None, processor=None):
        manifest = dedup_service.analyze_from_db(run_id)

    # Save manifest
    output_base = Path(options.output) if options.output else Path("processed")
    manifest_path = output_base / "dedup_manifest.json"
    save_manifest(manifest, manifest_path)
    logger.info("Manifest saved: %s", manifest_path)

    stats = manifest.get("statistics", {})
    logger.info("Statistics:")
    logger.info("  Total files: %d", stats.get("total_files_scanned", 0))
    logger.info("  Unique files: %d", stats.get("unique_files", 0))
    logger.info("  Duplicates found: %d", stats.get("duplicates_found", 0))
    logger.info(
        "  Space saved: %.1f MB", stats.get("space_saved_bytes", 0) / (1024 * 1024)
    )

    # Phase 3: Process with manifest
    phase_header("PHASE 3: PROCESS")

    success_count = 0
    failed_count = len(unmatched_exports)
    results: list[tuple[str, str]] = [(name, "FAILED") for name in unmatched_exports]
    upload_targets: list[tuple[str, str, str, str | None]] = []
    # Of all exports together, as files can be duplicates of those in another one
    outcomes = Outcomes()
    failed_exports: set[Path] = set()

    if parallel_enabled and len(dirs_to_process) > 1:
        # Parallel processing across exports
        logger.info(
            "Processing exports in parallel (%d processes)...", parallel_exports
        )

        from rich.progress import (
            Progress,
            SpinnerColumn,
            TextColumn,
            BarColumn,
            MofNCompleteColumn,
        )

        with ProcessPoolExecutor(max_workers=parallel_exports) as executor:
            futures = {
                executor.submit(
                    _process_export_worker_dedup,
                    str(export_dir),
                    threads,
                    str(log_file) if log_file else None,
                    str(manifest_path),
                    options.output,
                    temp_dir,
                    processor_filter,
                    events,
                    not options.skip_upload,
                ): export_dir
                for export_dir in dirs_to_process
            }

            with Progress(
                SpinnerColumn(),
                TextColumn("[bold blue]Processing exports..."),
                BarColumn(),
                MofNCompleteColumn(),
                console=console,
                transient=False,
                refresh_per_second=4,
            ) as progress:
                task = progress.add_task("Processing", total=len(futures))
                for future in as_completed(futures):
                    export_dir = futures[future]
                    progress.advance(task)
                    try:
                        (
                            _export_dir_str,
                            exp_success,
                            exp_failed,
                            exp_results,
                            exp_uploads,
                            exp_outcomes,
                        ) = future.result()
                        outcomes.add(exp_outcomes)
                        if exp_failed:
                            failed_exports.add(export_dir)
                        success_count += exp_success
                        failed_count += exp_failed
                        results.extend(exp_results)
                        upload_targets.extend(exp_uploads)
                    except Exception as e:
                        logger.error("Processing failed for %s: %s", export_dir.name, e)
                        failed_count += 1
                        failed_exports.add(export_dir)
                        results.append((f"{export_dir.name}", "ERROR"))
                        warn(events, "export_failed", export=export_dir.name)
    else:
        # Sequential processing
        for export_dir in dirs_to_process:
            section_header(f"Processing: {export_dir.name}")

            matching_processors = registry.detect_all(export_dir)

            # Filter to specified processor if --processor is used
            if processor_filter:
                matching_processors = [
                    p
                    for p in matching_processors
                    if p.get_name().lower() == processor_filter.lower()
                ]

            for idx, processor in enumerate(matching_processors, 1):
                processor_name = processor.get_name()
                # Look up preprocessed directory, fall back to original
                working_dir = preprocessed_dirs.get(
                    (export_dir, processor_name),
                    export_dir,
                )

                # Determine output directory using Platform/User structure
                # Note: Uses original export_dir for username extraction
                if options.output:
                    output_dir = build_processor_output_path(
                        processor.get_output_info(),
                        str(export_dir),
                        options.output,
                    )
                else:
                    output_dir = None

                _log_processor_start(
                    export_dir=export_dir,
                    processor_name=processor_name,
                    idx=idx,
                    total=len(matching_processors),
                    input_dir=export_dir,
                    working_dir=working_dir,
                    output_dir=output_dir,
                )

                processor_events = ProcessorEvents(
                    events, processor_name, export_dir.name
                )
                if not processor.supports_dedup():
                    processor_events.start()  # The others started in Phase 0
                started = perf_counter()
                status = "ERROR"
                try:
                    kwargs = {
                        "threads": threads,
                        "temp_dir": temp_dir,
                    }

                    with processor_events.activity(), recording(outcomes):
                        success = processor.process(
                            str(working_dir),
                            output_dir,
                            dedup_manifest=manifest,
                            **kwargs,
                        )
                    processor_events.finish("succeeded" if success else "failed")

                    if success:
                        success_count += 1
                        status = "SUCCESS"
                        results.append(
                            (f"{export_dir.name}/{processor.get_name()}", "SUCCESS")
                        )

                        # Collect upload targets for successful processing
                        targets = []
                        effective_output = None
                        if output_dir:
                            output_info = processor.get_output_info()
                            if output_info.service:
                                effective_output = str(
                                    Path(output_dir) / output_info.service
                                )
                            else:
                                effective_output = output_dir

                            targets = build_upload_targets(
                                processor, str(export_dir), effective_output
                            )
                            for up_path, album_name in targets:
                                upload_targets.append(
                                    (up_path, album_name, processor.get_name(), str(manifest_path))
                                )
                        if not options.skip_upload and not targets:
                            warn_not_uploaded(
                                events,
                                effective_output,
                                export=export_dir.name,
                                processor=processor_name,
                            )
                    else:
                        failed_count += 1
                        failed_exports.add(export_dir)
                        status = "FAILED"
                        results.append(
                            (f"{export_dir.name}/{processor.get_name()}", "FAILED")
                        )

                except Exception as e:
                    logger.error("    ERROR: %s", e)
                    failed_count += 1
                    failed_exports.add(export_dir)
                    status = "ERROR"
                    results.append(
                        (f"{export_dir.name}/{processor.get_name()}", "ERROR")
                    )
                    processor_events.finish("failed")
                finally:
                    _log_processor_end(
                        processor_name=processor_name,
                        idx=idx,
                        total=len(matching_processors),
                        status=status,
                        elapsed_s=perf_counter() - started,
                    )

    check_all(outcomes, failed_exports)

    phase_header("DEDUP PROCESSING COMPLETE")
    logger.info("Results: %d succeeded, %d failed", success_count, failed_count)

    # Clean up preprocessing cache
    cleanup_preprocessing_cache()

    # Clean up catalog entries from this run to free database space
    db.clear_run(run_id)

    return success_count, failed_count, results, upload_targets
