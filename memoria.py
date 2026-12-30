#!/usr/bin/env python3
"""
Memoria - Unified Media Processor

Automatically detects and runs all applicable processors for an input directory.
Unlike typical detection that finds ONE match, this finds ALL matches because
a single export can contain multiple types of data (e.g., Google export with
Photos + Chat + Voice).

Usage:
    memoria.py <input_dir> [-o output_dir] [-v] [--threads N]
    memoria.py --originals <dir> --parallel
    memoria.py --list-processors
    memoria.py serve
    memoria.py runs
    memoria.py captions
    memoria.py update-paths OLD NEW
"""

import argparse
import logging
import os
import sys
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

# Add current directory to path for imports
sys.path.insert(0, str(Path(__file__).parent))

# Set up module logger
logger = logging.getLogger(__name__)

from processors.registry import ProcessorRegistry  # noqa: E402
from common.config.env import load_dotenv_file  # noqa: E402
from common.config.runtime import parse_bool_env  # noqa: E402
from common.output.console import console  # noqa: E402
from common.output.logging import get_logs_dir, setup_logging  # noqa: E402
from common.runs import (  # noqa: E402
    JsonlEvents,
    NullEvents,
    RunOptions,
    SeveralEvents,
    execute_run,
    new_run_id,
)
from common.runs.registry import (  # noqa: E402
    is_known_processor,
    load_all_processors,
)

# Part of this module's interface, see tests/test_dedup/test_dedup_orchestration.py
from common.runs.dedup import (  # noqa: E402, F401
    _build_catalog_worker,
    _preprocess_worker,
    _process_export_worker_dedup,
    run_phased_dedup_processing,
)


def main():
    """Main entry point"""
    if sys.argv[1:2] == ["serve"]:
        from viewer.serve import main as serve

        return serve(sys.argv[2:])
    if sys.argv[1:2] == ["runs"]:
        from viewer.runs.command import main as runs

        return runs(sys.argv[2:])
    if sys.argv[1:2] == ["captions"]:
        from viewer.captions.command import main as captions

        return captions(sys.argv[2:])
    if sys.argv[1:2] == ["import-messages"]:  # Only for the site, so not documented
        from viewer.runs.import_step import main as import_messages

        return import_messages(sys.argv[2:])
    if sys.argv[1:2] == ["update-paths"]:
        from viewer.update_paths import main as update_paths

        return update_paths(sys.argv[2:])

    parser = argparse.ArgumentParser(
        description="Process media exports. Automatically detects and runs all applicable processors.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Process export in current directory with default outputs
  %(prog)s /path/to/export
  
  # Process with custom output base directory
  %(prog)s /path/to/export -o /path/to/output
  
  # Upload previously processed export (scans Platform/Username/Service structure)
  %(prog)s --upload-only /path/to/processed/output
  
  # Upload everything, even photos that Immich has from another backup
  %(prog)s /path/to/export -o /path/to/output --no-skip-uploaded

  # See how many extra copies Immich has of the same photos
  %(prog)s --find-copies /path/to/output

  # Check that everything arrived in Immich
  %(prog)s --check-uploaded /path/to/output

  # Process multiple exports sequentially
  %(prog)s --originals /path/to/originals_folder -o /path/to/output
  
  # Process multiple exports in parallel (auto-sized)
  %(prog)s --originals /path/to/originals_folder -o /path/to/output --parallel
  
  # List all available processors
  %(prog)s --list-processors
        """,
    )

    parser.add_argument(
        "input_dir",
        nargs="?",
        help="Input directory containing media export",
    )
    parser.add_argument(
        "--originals",
        help="Directory containing multiple export folders to process",
    )
    parser.add_argument(
        "--processor",
        metavar="NAME",
        help="Only run the specified processor (case-insensitive). Use --list-processors to see available names.",
    )
    parser.add_argument(
        "--parallel",
        action="store_true",
        help="Enable parallel export processing when using --originals (auto-sizes process count)",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="Output base directory (each processor creates its own subdirectory)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        dest="verbosity",
        action="count",
        default=0,
        help="Set verbosity (-v for summaries, -vv for file-level details)",
    )
    parser.add_argument(
        "--threads",
        "-t",
        type=int,
        help="Number of threads for within-export processing (default: auto based on mode)",
    )
    parser.add_argument(
        "--list-processors",
        action="store_true",
        help="List all available processors and exit",
    )

    parser.add_argument(
        "--events-file",
        metavar="PATH",
        help="Append what the run is doing to this file, as one JSON object per line",
    )
    parser.add_argument(
        "--data",
        metavar="DIR",
        help="Data folder of memoria serve, which then lists the run if its exports are "
        "in the folder of --run-exports (default: MEMORIA_DATA, or else the one that "
        "memoria serve uses)",
    )
    parser.add_argument(
        "--no-record",
        action="store_true",
        help="Don't list the run in the web interface",
    )

    # Immich/.env integration
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="Skip uploading processed output to Immich",
    )
    parser.add_argument(
        "--upload-only",
        metavar="PATH",
        help="Upload-only mode: upload processed output to Immich (skips processing). "
        "Scans Platform/Username/Service directory structure to determine album names.",
    )
    parser.add_argument(
        "--skip-uploaded",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Don't upload photos and videos that Immich already has, also if another "
        "backup had them with other details. They are added to the album instead. This "
        "is the default",
    )
    parser.add_argument(
        "--remember-uploaded",
        metavar="PATH",
        help="Find out which files of processed output are in Immich already, so that "
        "--skip-uploaded recognizes them. Uploads and changes nothing in Immich",
    )
    parser.add_argument(
        "--check-uploaded",
        metavar="PATH",
        help="Check that everything in processed output, or in a folder of them, is in "
        "Immich. Changes nothing. Add -v to list the files that are missing",
    )
    parser.add_argument(
        "--check-names",
        metavar="PATH",
        help="With --check-uploaded: write the names of the files that are missing, "
        "couldn't be checked or are not in their album to this file, as JSON",
    )
    parser.add_argument(
        "--find-copies",
        metavar="PATH",
        help="Count the extra copies that Immich has of the same photos and videos in "
        "processed output, or in a folder of them. Changes nothing without "
        "--move-to-trash",
    )
    parser.add_argument(
        "--move-to-trash",
        metavar="NUMBER",
        type=int,
        help="With --find-copies: move the copies to the trash of Immich. Takes the "
        "number that --find-copies showed, and does nothing if it is another one now",
    )
    parser.add_argument(
        "--immich-url",
        help="Immich server URL (overrides env/.env IMMICH_INSTANCE_URL)",
    )
    parser.add_argument(
        "--immich-key",
        help="Immich API key (overrides env/.env IMMICH_API_KEY)",
    )
    parser.add_argument(
        "--immich-concurrency",
        type=int,
        default=None,
        help="Number of concurrent uploads (default 4; overrides env/.env IMMICH_UPLOAD_CONCURRENCY)",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to .env file to load (default: ./.env if present)",
    )
    parser.add_argument(
        "--file-log-level",
        choices=["debug", "info"],
        default="debug",
        help="Log level for file output: 'debug' (default) captures all details, "
        "'info' produces smaller logs with only phase summaries",
    )
    parser.add_argument(
        "--immich-tag-platforms",
        action="store_true",
        dest="immich_tag_platforms",
        default=None,
        help="Enable platform tagging for uploaded assets (default when Immich is enabled)",
    )
    parser.add_argument(
        "--no-immich-tag-platforms",
        action="store_false",
        dest="immich_tag_platforms",
        help="Disable platform tagging for uploaded assets",
    )

    args = parser.parse_args()

    # Validate --upload-only arguments
    if args.upload_only:
        if args.skip_upload:
            parser.error("--upload-only and --skip-upload are mutually exclusive")
            return 1
        if args.input_dir:
            parser.error(
                "--upload-only does not accept input_dir. "
                "Pass only --upload-only /path/to/processed/output"
            )
            return 1
        if args.originals:
            parser.error(
                "--upload-only is not compatible with --originals (process multiple exports separately)"
            )
            return 1

    # These only compare processed output with Immich
    comparing = {
        "--remember-uploaded": args.remember_uploaded,
        "--check-uploaded": args.check_uploaded,
        "--find-copies": args.find_copies,
    }
    chosen = [option for option, path in comparing.items() if path]
    compares = bool(chosen)
    if compares and (
        args.input_dir
        or args.originals
        or args.upload_only
        or args.skip_upload
        or len(chosen) > 1
    ):
        parser.error(
            f"{chosen[0]} only takes a folder with processed output. It can't be combined "
            "with other folders or --skip-upload"
        )
    if args.check_names and not args.check_uploaded:
        parser.error("--check-names needs --check-uploaded")
    if args.move_to_trash is not None and not args.find_copies:
        parser.error("--move-to-trash needs --find-copies")
    if args.move_to_trash is not None and args.move_to_trash < 1:
        parser.error("--move-to-trash needs the number that --find-copies showed")

    # Load .env early (CLI > env > .env precedence is enforced later when reading values)
    load_dotenv_file(args.env_file)

    # Resolve parallel enabled: CLI > env > default false
    # Skip parallel for --upload-only mode (it doesn't do any processing)
    if args.upload_only or compares:
        parallel_enabled = False
    else:
        parallel_enabled = args.parallel
        if not parallel_enabled:
            env_parallel = os.environ.get("MEMORIA_PARALLEL")
            parallel_enabled = parse_bool_env(env_parallel) if env_parallel else False

        # Validate --parallel requires --originals
        if parallel_enabled and not args.originals:
            parser.error("--parallel (or MEMORIA_PARALLEL=true) requires --originals")
            return 1

    # Generate unique run_id for this processing session
    run_id = new_run_id()

    # Configure logging
    log_file = None
    if args.verbosity:
        # Create logs directory if it doesn't exist
        logs_dir = get_logs_dir()
        logs_dir.mkdir(parents=True, exist_ok=True)

        log_file = (
            logs_dir
            / f"{run_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.memoria.log"
        )
    # Map string log level to logging constant
    file_log_level = logging.DEBUG if args.file_log_level == "debug" else logging.INFO
    setup_logging(
        verbosity=args.verbosity,
        log_file=str(log_file) if log_file else None,
        file_log_level=file_log_level,
    )
    logger.info("Run ID: %s", run_id)

    # Initialize registry and load all processors
    registry = ProcessorRegistry()
    load_all_processors(registry)

    # Validate --processor argument if provided
    if args.processor and not is_known_processor(registry, args.processor):
        return 1

    # Handle --list-processors
    if args.list_processors:
        console.print("[bold]Available processors:[/bold]")
        console.print()
        processors = registry.get_all_processors()
        if not processors:
            console.print("  No processors loaded.")
        else:
            for processor in processors:
                console.print(
                    f"  [cyan]{processor.get_name():30s}[/cyan] (priority: {processor.get_priority()})"
                )
        console.print()
        console.print(f"Total: {registry.get_processor_count()} processor(s)")
        return 0

    # Require input_dir or --originals if not listing processors or uploading
    if not (args.input_dir or args.originals or args.upload_only or compares):
        parser.error("either input_dir or --originals is required")
        return 1

    # Ensure only one is specified
    if args.input_dir and args.originals:
        parser.error("cannot specify both input_dir and --originals")
        return 1

    options = RunOptions(
        input_dir=args.input_dir,
        originals=args.originals,
        upload_only=args.upload_only,
        remember_uploaded=args.remember_uploaded,
        check_uploaded=args.check_uploaded,
        check_names=args.check_names,
        find_copies=args.find_copies,
        move_to_trash=args.move_to_trash,
        output=args.output,
        processor=args.processor,
        parallel=parallel_enabled,
        threads=args.threads,
        verbosity=args.verbosity,
        skip_upload=args.skip_upload,
        skip_uploaded=args.skip_uploaded,
        immich_url=args.immich_url,
        immich_key=args.immich_key,
        immich_concurrency=args.immich_concurrency,
        immich_tag_platforms=args.immich_tag_platforms,
        log_file=log_file,
        run_id=run_id,
    )
    events = (
        JsonlEvents(args.events_file, run_id) if args.events_file else NullEvents()
    )
    if args.no_record:
        recording = nullcontext(NullEvents())
    else:
        from viewer.runs.command_line import recorded_events
        from viewer.serve import default_data_dir

        data = args.data or os.environ.get("MEMORIA_DATA") or default_data_dir()
        recording = recorded_events(Path(data).expanduser().resolve(), options)
    try:
        with recording as recorded:
            result = execute_run(
                options, SeveralEvents(events, recorded), registry=registry
            )
    except KeyboardInterrupt:
        if not compares:
            raise
        console.print(
            "Stopped. What was found until now is remembered."
            if args.remember_uploaded
            else "Stopped. Copies that were moved already are in the trash of Immich."
            if args.move_to_trash
            else "Stopped. The check isn't finished, so it says nothing."
        )
        return 130
    return 0 if result.ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        # Restore terminal state in case Rich progress bars left it in a bad state
        # This handles cases where Ctrl+C or crashes occur during progress rendering
        try:
            os.system("stty sane 2>/dev/null")
        except Exception:
            pass
