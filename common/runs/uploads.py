"""Upload processed files to Immich."""

import logging
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from queue import Empty as QueueEmpty
from typing import Any, Callable, Dict, List, Optional, Tuple

from common.output.logging import get_logs_dir
from common.runs.events import EventSink, NullEvents, report_activity, warn
from common.runs.options import RunResult
from common.upload.archive_check import AlbumFiles
from common.upload.immich import upload as immich_upload
from common.upload.immich_api import ImmichAPIError
from common.upload.new_files import NewFileUploader
from common.upload.platform_tagging import apply_platform_tags_for_upload_target

logger = logging.getLogger(__name__)


def _ignore_patterns() -> List[str]:
    """Return the patterns of files that are never uploaded.

    The same as the defaults of common.upload.immich.upload().
    """
    env_ignore = os.environ.get("IMMICH_IGNORE_PATTERNS")
    if env_ignore:
        return [p.strip() for p in env_ignore.split(",") if p.strip()]
    return ["issues/**", "**/*matching/**"]


class Uploader:
    """Uploads albums, reports them as events and counts how they went."""

    def __init__(self, events: Optional[EventSink] = None):
        self.events: EventSink = events or NullEvents()
        self.succeeded = 0
        self.failed = 0
        # Set to leave out what Immich already has
        self.new_files: Optional[NewFileUploader] = None
        self._assets: Optional[Dict[Path, str]] = None

    def upload(
        self, *, path: str, album: str, processor: Optional[str] = None, **kwargs: Any
    ) -> int:
        """Upload a folder to an album.

        Args:
            path: Folder to upload.
            album: Album name in Immich.
            processor: Processor that made the files, if known.
            **kwargs: Passed on to common.upload.immich.upload().

        Returns:
            Exit code of the Immich command line tool, 0 for success.
        """
        self._assets = None
        fields = {"album": album, "processor": processor}
        if self.new_files:
            return self._upload_new_files(self.new_files, path, fields, kwargs)
        if self.events.enabled:
            fields["files"] = self._count_files(path)
        self.events.emit("upload_started", **fields)
        ok = False
        try:
            rc = immich_upload(path=path, album=album, **kwargs)
            ok = rc == 0
            return rc
        finally:
            if ok:
                self.succeeded += 1
            else:
                self.failed += 1
            self.events.emit(
                "upload_finished", **fields, status="succeeded" if ok else "failed"
            )

    def _upload_new_files(
        self,
        new_files: NewFileUploader,
        path: str,
        fields: Dict[str, Any],
        kwargs: Dict[str, Any],
    ) -> int:
        """Upload what Immich doesn't have yet. Returns 0 if everything is there now."""
        started = False

        def start() -> None:
            nonlocal started
            started = True
            self.events.emit("upload_started", **fields)

        ok = False
        counts: Dict[str, int] = {}
        try:
            files = _collect_upload_files(Path(path), _ignore_patterns())
            fields["files"] = len(files)
            with report_activity(self.events, export=None, processor=None):
                outcome = new_files.upload(
                    files,
                    Path(path),
                    fields["album"],
                    send=immich_upload,
                    on_start=start,
                    **kwargs,
                )
            ok = outcome.returncode == 0
            found = outcome.counts
            counts = {
                "new": found.new,
                "already_uploaded": found.already_uploaded,
                "in_trash": found.in_trash,
                "unsupported": found.unsupported,
            }
            self._assets = outcome.assets
            if outcome.details_failed:
                warn(self.events, "details_not_added", album=fields["album"])
            logger.info(
                "  %s: %d new, %d already in Immich, %d in its trash",
                fields["album"],
                found.new,
                found.already_uploaded,
                found.in_trash,
            )
            return outcome.returncode
        except (ImmichAPIError, ValueError) as e:
            logger.error("  Immich can't say what it has, so this stops here: %s", e)
            warn(self.events, "upload_check_failed", album=fields["album"])
            return 1
        except (OSError, sqlite3.Error) as e:
            logger.error("  Could not remember or prepare uploads: %s", e)
            warn(self.events, "upload_memory_failed", album=fields["album"])
            return 1
        finally:
            if not started:
                fields.setdefault("files", None)
                self.events.emit("upload_started", **fields)
            if ok:
                self.succeeded += 1
            else:
                self.failed += 1
            self.events.emit(
                "upload_finished",
                **fields,
                status="succeeded" if ok else "failed",
                **counts,
            )

    def tagging_options(self) -> Dict[str, Any]:
        """Return what tagging has to know about the last upload."""
        return {} if self._assets is None else {"assets": self._assets}

    @staticmethod
    def _count_files(path: str) -> Optional[int]:
        try:
            return len(_collect_upload_files(Path(path), _ignore_patterns()))
        except OSError:
            return None


def warn_not_uploaded(events: EventSink, output: Optional[str], **fields: Any) -> None:
    """Report that nothing of a processed export is uploaded.

    Args:
        events: Receives the warning.
        output: Folder with the files, or None if it isn't known.
        **fields: What was processed.
    """
    empty = output is not None and Uploader._count_files(output) == 0
    warn(events, "no_upload_targets" if empty else "upload_not_attempted", **fields)


def upload_and_tag(
    uploader: Uploader,
    *,
    path: str,
    album: str,
    processor: str,
    url: Optional[str],
    key: Optional[str],
    concurrency: int,
    skip_hash: bool,
    tag_platforms: bool,
) -> None:
    """Upload a folder to an album and tag its files.

    Problems are logged and reported, but not raised: they don't fail the run.
    """
    try:
        rc = uploader.upload(
            path=path,
            album=album,
            processor=processor,
            url=url,
            key=key,
            skip_hash=skip_hash,
            concurrency=concurrency,
            include_hidden=False,
            recursive=True,
        )
    except Exception as e:
        logger.error("  Upload failed for %s -> %s: %s", path, album, e)
        return
    if rc != 0:
        logger.warning("  %s -> %s from %s (rc=%d)", processor, album, path, rc)
        return
    logger.info("  %s -> %s from %s", processor, album, path)

    if not tag_platforms:
        return
    try:
        tagged = apply_platform_tags_for_upload_target(
            upload_path=path,
            album_name=album,
            dedup_manifest_path=None,
            immich_url=url,
            immich_key=key,
            **uploader.tagging_options(),
        )
        for platform, count in (tagged or {}).items():
            logger.info("    Tagged %d assets with %s", count, platform)
    except Exception as e:
        logger.warning("    Platform tagging failed: %s", e)
        warn(uploader.events, "tagging_failed", album=album)


def upload_worker_thread(
    upload_queue,
    immich_url: str,
    immich_key: str,
    immich_concurrency: int,
    immich_skip_hash: bool,
    stop_event: threading.Event,
    tag_platforms: bool = True,
    uploader: Optional[Uploader] = None,
) -> None:
    """Worker thread that processes upload tasks sequentially

    This thread runs concurrently with processing, consuming upload tasks
    from the queue and executing them one export at a time.

    Args:
        upload_queue: Multiprocessing queue containing (export_name, upload_tasks) tuples
            where upload_tasks is a list of (up_path, album_name, processor_name, manifest_path) tuples
        immich_url: Immich server URL
        immich_key: Immich API key
        immich_concurrency: Number of concurrent uploads per task
        immich_skip_hash: Whether to skip hash checking
        stop_event: Event to signal thread should stop
        tag_platforms: Whether to apply platform tags after upload
        uploader: Reports and counts the uploads
    """
    uploader = uploader or Uploader()
    logger.info("[Upload Worker] Started - will process uploads sequentially")

    while not stop_event.is_set():
        try:
            # Wait for an upload task (timeout so we can check stop_event)
            try:
                export_name, upload_tasks = upload_queue.get(timeout=0.5)
            except (QueueEmpty, TimeoutError):
                continue  # Queue empty, check stop_event and try again

            if upload_tasks is None:
                # Sentinel value to stop
                break

            # Process all uploads for this export
            logger.info(
                "[Upload Worker] Processing %s (%d upload(s))",
                export_name,
                len(upload_tasks),
            )

            for idx, (up_path, album_name, processor_name, manifest_path) in enumerate(
                upload_tasks, 1
            ):
                logger.info(
                    "  [%d/%d] %s -> %s",
                    idx,
                    len(upload_tasks),
                    processor_name,
                    album_name,
                )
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
                        logger.info("    Completed (rc=%d)", rc)
                        # Apply platform tags if enabled
                        if tag_platforms:
                            try:
                                # Use manifest path from task tuple (already resolved)
                                tag_results = apply_platform_tags_for_upload_target(
                                    upload_path=up_path,
                                    album_name=album_name,
                                    dedup_manifest_path=manifest_path,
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
                                warn(uploader.events, "tagging_failed", album=album_name)
                    else:
                        logger.warning("    Completed with issues (rc=%d)", rc)
                except Exception as e:
                    logger.error("    Failed: %s", e)

            logger.info("[Upload Worker] Completed %s", export_name)

        except Exception as e:
            logger.error("[Upload Worker] Error: %s", e)

    logger.info("[Upload Worker] Stopped")


def _collect_upload_files(
    path: Path,
    ignore_patterns: list[str],
    on_error: Optional[Callable[[OSError], None]] = None,
) -> list[Path]:
    """Collect all files that will be uploaded from a directory.

    Uses common/files/scanner.iter_all_files for consistent file scanning.

    Args:
        path: Path to scan for files
        ignore_patterns: List of glob patterns to ignore
        on_error: Called for each folder that can't be read

    Returns:
        List of file paths that will be uploaded
    """
    from common.files.scanner import iter_all_files

    if not path.exists():
        return []

    if path.is_file():
        return [path]

    return list(
        iter_all_files(
            path, ignore_patterns=ignore_patterns, skip_hidden=True, on_error=on_error
        )
    )


def _scan_platform_username_service_structure(
    output_path: Path,
) -> list[tuple[str, str]]:
    """Scan Platform/Username/Service directory structure and build upload targets.

    This function scans a processed output directory that follows the
    Platform/Username/Service structure and builds album names directly
    from the directory structure.

    Directory structure:
        output_path/
            Platform1/
                username1/
                    service1/  -> Album: Platform1/username1/service1
                    service2/  -> Album: Platform1/username1/service2
                    public-media/  (intermediate folder)
                        posts/   -> Album: Platform1/username1/posts
                        stories/ -> Album: Platform1/username1/stories
                username2/
                    (files)    -> Album: Platform1/username2 (no service)
            iMessage/
                device/
                    messages/  -> Album: iMessage/device (messages is implicit)
            Discord/
                username/
                    messages/  -> Album: Discord/username (messages is implicit)

    Args:
        output_path: Root of processed output directory.

    Returns:
        List of (path, album) tuples for upload.
    """
    # Known platforms (match description.py constants)
    known_platforms = {"Google", "Instagram", "Snapchat", "Discord", "iMessage"}

    # Platforms where "messages" is implicit and should not appear in album name
    # For these, we upload from the messages/ subdirectory but use simplified album name
    messaging_only_platforms = {"Discord", "iMessage"}

    # Known services (helps distinguish service dirs from other content)
    known_services = {
        "photos",
        "chat",
        "voice",
        "messages",
        "memories",
        "stories",
        "posts",
        "reels",
        "archived_posts",
        "profile",
        "other",
    }

    # Intermediate folders that may contain services (e.g., public-media)
    intermediate_folders = {"public-media"}

    targets = []

    def _add_service_targets(
        base_dir: Path, platform: str, username: str
    ) -> list[tuple[str, str]]:
        """Scan a directory for service subdirectories and return targets."""
        result = []
        for item in base_dir.iterdir():
            if not item.is_dir():
                continue
            item_name = item.name.lower()
            if item_name in known_services:
                album = f"{platform}/{username}/{item_name}"
                result.append((str(item), album))
        return result

    # Scan for Platform directories
    for platform_dir in output_path.iterdir():
        if not platform_dir.is_dir():
            continue

        platform_name = platform_dir.name
        if platform_name not in known_platforms:
            # Not a recognized platform, skip
            continue

        # Scan for username directories under this platform
        for username_dir in platform_dir.iterdir():
            if not username_dir.is_dir():
                continue

            username = username_dir.name

            # Handle messaging-only platforms (Discord, iMessage)
            # These have implicit "messages" - upload from messages/ but use simple album name
            if platform_name in messaging_only_platforms:
                messages_dir = username_dir / "messages"
                if messages_dir.exists() and messages_dir.is_dir():
                    # Upload from messages/ subdirectory with simplified album name
                    album = f"{platform_name}/{username}"
                    targets.append((str(messages_dir), album))
                else:
                    # No messages subdir, upload username dir directly
                    album = f"{platform_name}/{username}"
                    targets.append((str(username_dir), album))
                continue

            # Handle other platforms with explicit service directories
            found_services = False

            # Scan for service directories and intermediate folders
            for item in username_dir.iterdir():
                if not item.is_dir():
                    continue

                item_name = item.name.lower()

                if item_name in known_services:
                    # Direct service directory
                    album = f"{platform_name}/{username}/{item_name}"
                    targets.append((str(item), album))
                    found_services = True

                elif item_name in intermediate_folders:
                    # Intermediate folder (e.g., public-media) - scan inside
                    nested_targets = _add_service_targets(item, platform_name, username)
                    if nested_targets:
                        targets.extend(nested_targets)
                        found_services = True

            if not found_services:
                # No service subdirs found, upload the username dir directly
                album = f"{platform_name}/{username}"
                targets.append((str(username_dir), album))

    return targets


def _build_upload_only_targets(upload_path: Path) -> list[tuple[str, str]]:
    """Derive upload-only targets (path + album name).

    Upload-only mode scans the processed output directory for a
    Platform/Username/Service directory structure and builds album names directly.
    """
    return _scan_platform_username_service_structure(upload_path)


def list_upload_only_albums(output: Path) -> list[str]:
    """List the albums that --upload-only would upload a processed output to."""
    try:
        targets = _build_upload_only_targets(output)
        patterns = _ignore_patterns()
        return [
            album for path, album in targets if _collect_upload_files(Path(path), patterns)
        ]
    except OSError:
        return []


def is_processed_output(path: Path) -> bool:
    """Whether a folder has the structure of processed output.

    Raises:
        OSError: If the folders of the platforms and accounts can't be listed.
    """
    return bool(_find_upload_folders(path))


def _find_upload_folders(output: Path) -> List[Tuple[str, Optional[str]]]:
    folders: List[Tuple[str, Optional[str]]] = [*_build_upload_only_targets(output)]
    # Exports that were processed together. The folder doesn't say which album they
    # went to
    together = sorted(output.glob("*_consolidated"))
    return folders + [(str(p), None) for p in together if p.is_dir()]


def list_upload_groups(
    output: Path, on_error: Optional[Callable[[OSError], None]] = None
) -> List[AlbumFiles]:
    """List what an upload of a processed output would send, by album.

    Args:
        output: Processed output.
        on_error: Called for each folder that can't be read.

    Returns:
        Files with their album. Nothing if the folder isn't processed output.

    Raises:
        OSError: If the folders of the platforms and accounts can't be listed.
    """
    patterns = _ignore_patterns()
    return [
        AlbumFiles(_collect_upload_files(Path(path), patterns, on_error), album)
        for path, album in _find_upload_folders(output)
    ]


def upload_only_mode(
    upload_path: Path,
    immich_url: str,
    immich_key: str,
    immich_concurrency: int,
    immich_skip_hash: bool,
    tag_platforms: bool = True,
    uploader: Optional[Uploader] = None,
) -> RunResult:
    """Handle upload-only mode: upload existing processed files to Immich."""
    uploader = uploader or Uploader()
    logger.info("Upload-only mode")
    logger.info("Processed output: %s", upload_path)

    # Create logs directory and upload log file
    logs_dir = get_logs_dir()
    logs_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_prefix = "upload"
    log_filename = f"{log_prefix}_{upload_path.name}_{timestamp}.memoria.log"
    log_file = logs_dir / log_filename

    logger.info("Upload log will be saved to: %s", log_file)

    # Validate path
    if not upload_path.exists():
        logger.error("Processed output directory does not exist: %s", upload_path)
        return RunResult(unit="upload", reason="input_not_found")

    ignore_patterns = _ignore_patterns()

    # Derive upload targets
    logger.info("Scanning directory structure for upload targets...")
    all_targets = _build_upload_only_targets(upload_path)

    if not all_targets:
        logger.error("No Platform/Username/Service structure found in: %s", upload_path)
        logger.error(
            "Expected structure: Platform/username/service (e.g., Google/johndoe/photos)"
        )
        return RunResult(unit="upload", reason="nothing_to_upload")

    logger.info("Found %d upload target(s):", len(all_targets))
    for up_path, album_name in all_targets:
        logger.info("  - %s -> %s", Path(up_path).name, album_name)

    # Compute dedup manifest path once from upload root
    dedup_manifest_path = upload_path / "dedup_manifest.json"
    manifest_str = str(dedup_manifest_path) if dedup_manifest_path.exists() else None
    if manifest_str:
        logger.info("Using dedup manifest: %s", dedup_manifest_path)

    # Open log file for writing
    with open(log_file, "w", encoding="utf-8") as log:
        log.write("Upload-Only Mode Log\n")
        log.write(f"{'=' * 70}\n")
        log.write(f"Timestamp: {timestamp}\n")
        log.write(f"Processed output: {upload_path}\n")
        log.write(f"Ignore patterns: {', '.join(ignore_patterns)}\n")
        log.write(f"{'=' * 70}\n\n")

        # Perform uploads
        logger.info("Starting Immich uploads:")

        success_count = 0
        failed_count = 0
        results = []
        total_files_uploaded = 0

        for idx, (up_path, album_name) in enumerate(all_targets, 1):
            separator = "=" * 70
            logger.info(separator)
            logger.info("[%d/%d] Uploading: %s", idx, len(all_targets), album_name)
            logger.info(separator)

            try:
                # Collect files that will be uploaded
                files_to_upload = _collect_upload_files(Path(up_path), ignore_patterns)

                # Log upload details
                log.write(f"Album: {album_name}\n")
                log.write(f"Upload path: {up_path}\n")
                log.write(f"Files ({len(files_to_upload)}):\n")

                for file_path in files_to_upload:
                    log.write(f"  {file_path}\n")
                log.write("\n")

                total_files_uploaded += len(files_to_upload)

                # Perform the actual upload
                rc = uploader.upload(
                    path=up_path,
                    album=album_name,
                    url=immich_url,
                    key=immich_key,
                    skip_hash=immich_skip_hash,
                    concurrency=immich_concurrency,
                    include_hidden=False,
                    recursive=True,
                )
                if rc == 0:
                    logger.info(
                        "  %s: completed (%d files)", album_name, len(files_to_upload)
                    )
                    # Apply platform tags if enabled
                    if tag_platforms:
                        try:
                            # Use pre-computed manifest path from upload root
                            tag_results = apply_platform_tags_for_upload_target(
                                upload_path=up_path,
                                album_name=album_name,
                                dedup_manifest_path=manifest_str,
                                immich_url=immich_url,
                                immich_key=immich_key,
                                ignore_patterns=ignore_patterns,
                                **uploader.tagging_options(),
                            )
                            if tag_results:
                                for platform, count in tag_results.items():
                                    logger.info(
                                        "    Tagged %d assets with %s", count, platform
                                    )
                                    log.write(f"    Tagged: {platform} ({count} assets)\n")
                        except Exception as e:
                            logger.warning("    Platform tagging failed: %s", e)
                            warn(uploader.events, "tagging_failed", album=album_name)
                            log.write(f"    Platform tagging failed: {e}\n")
                else:
                    logger.warning(
                        "  %s: completed with issues (rc=%d, %d files)",
                        album_name,
                        rc,
                        len(files_to_upload),
                    )

                # Log result
                log.write(
                    f"  Upload result: {'SUCCESS' if rc == 0 else f'FAILED (rc={rc})'}\n\n"
                )

                if rc == 0:
                    success_count += 1
                    results.append((album_name, "SUCCESS"))
                else:
                    failed_count += 1
                    results.append((album_name, "FAILED"))

            except Exception as e:
                logger.error("  Upload failed for %s: %s", album_name, e)
                log.write(f"Album: {album_name}\n")
                log.write(f"  ERROR: {e}\n\n")
                failed_count += 1
                results.append((album_name, "ERROR"))

        # Write summary to log
        log.write(f"{'=' * 70}\n")
        log.write("SUMMARY\n")
        log.write(f"{'=' * 70}\n")
        log.write(f"Total files logged: {total_files_uploaded}\n")
        log.write(f"Upload tasks: {success_count} succeeded, {failed_count} failed\n")
        log.write(f"{'=' * 70}\n")

    # Summary
    separator = "=" * 70
    logger.info(separator)
    logger.info("UPLOAD SUMMARY")
    logger.info(separator)
    logger.info("Total files: %d", total_files_uploaded)
    logger.info("Upload tasks: %d succeeded, %d failed", success_count, failed_count)
    logger.info("Upload log saved to: %s", log_file)
    logger.info(separator)

    return RunResult(
        succeeded=success_count, failed=failed_count, unit="upload", results=results
    )
