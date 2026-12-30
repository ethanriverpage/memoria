#!/usr/bin/env python3
"""
Failure Tracker Module

Tracks preprocessing and processing failures including:
- Orphaned media (files without metadata)
- Orphaned metadata (metadata without files)
- Processing failures (files that failed during processing)
- Failed copies (files of the export that could not be written to the output)

Generates detailed JSON reports and organizes failed files.
"""

import filecmp
import hashlib
import json
import logging
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from common.dedup.hashing import compute_content_hash
from common.failures.outcomes import FailedCopy, current, note_moved, note_reported
from common.files.utils import copy_file, short_path

logger = logging.getLogger(__name__)

# Reason for media that is there, but of a type that no processor handles
UNSUPPORTED_TYPE = "Unsupported file type"


def _find_name(path: Path, is_same: Callable[[Path], bool]) -> Path:
    """Return a name that is free, or that has the same content already.

    Args:
        path: The name to use if possible. Others get a number.
        is_same: Whether an existing file has the content that is to be saved.
    """
    found, counter = path, 1
    while found.exists() and not is_same(found):
        found = path.with_name(f"{path.stem}_{counter}{path.suffix}")
        counter += 1
    return found


def report_file_name(report_namespace: Optional[str] = None) -> str:
    """Return the name of a report. Without a namespace it can only be the only one."""
    if report_namespace:
        return f"failure-report__{report_namespace}.json"
    return "failure-report.json"


def copy_to_issues(
    entries: List[Dict[str, Any]], output_dir: Path, dest_dir: Path
) -> int:
    """Copy the files that entries of a report are about, and note where they went.

    Preserves original filenames. Files that an earlier run copied are not added again.

    Args:
        entries: Entries with a file_path and a context
        output_dir: Folder that has the issues folder
        dest_dir: Folder in there

    Returns:
        Number of files that are there now
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for entry in entries:
        context = entry.setdefault("context", {})
        paths = [Path(entry["file_path"]), *map(Path, context.get("other_copies", []))]
        source = next((path for path in paths if path.exists()), None)
        if source is None:
            logger.warning(f"File no longer exists: {short_path(paths[0])}")
            context["copy_error"] = "Source file not found"
            continue
        try:
            dest = _find_name(
                dest_dir / source.name,
                lambda path: filecmp.cmp(source, path, shallow=False),
            )
            if not dest.exists():
                copy_file(source, dest)
            context["copied_to"] = str(dest.relative_to(output_dir))
            # The same file can be in the reports of several runs
            context["content_hash"] = compute_content_hash(dest)
            copied += 1
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to copy {short_path(source)} to issues/: {e}")
            context["copy_error"] = str(e)
    return copied


def note_entries(report: Dict[str, Any]) -> None:
    """Remember which files of the export have an entry in a report."""
    matching = report["failed_matching"]
    for entry in (*matching["orphaned_media"], *report.get("failed_copies", [])):
        note_reported(entry["file_path"])
    for entry in matching["orphaned_metadata"]:
        # Files that are there, but have no content
        if entry["context"].get("source_path"):
            note_reported(entry["context"]["source_path"])


def write_report(path: Path, report: Dict[str, Any]) -> None:
    """Write a report at once, as the web interface can read it at any time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    unfinished = path.with_name(f".{uuid.uuid4().hex}.part")
    try:
        with open(unfinished, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        unfinished.replace(path)
    finally:
        unfinished.unlink(missing_ok=True)


class FailureTracker:
    """
    Tracks failures during preprocessing and processing.

    Captures orphaned media, orphaned metadata, and processing failures,
    then generates comprehensive JSON reports and organizes failed files.
    """

    def __init__(
        self,
        processor_name: str,
        export_directory: str,
        report_namespace: Optional[str] = None,
    ):
        """
        Initialize failure tracker.

        Args:
            processor_name: Name of the processor (e.g., "Google Photos")
            export_directory: Path to the export directory being processed
            report_namespace: Added to the name of the report, as several exports can
                share an output folder
        """
        self.processor_name = processor_name
        self.export_directory = export_directory
        self.report_namespace = report_namespace
        self.is_handled = False
        self.timestamp = datetime.now().isoformat()

        # Track failures
        self.orphaned_media: List[Dict[str, Any]] = []
        self.orphaned_metadata: List[Dict[str, Any]] = []
        self.processing_failures: List[Dict[str, Any]] = []
        self.export_failures: List[Dict[str, Any]] = []
        self.failed_copies: List[Dict[str, Any]] = []

        outcomes = current()
        if outcomes:
            outcomes.add_tracker(self)

    def add_orphaned_media(
        self,
        media_path: Path,
        reason: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Track a media file that has no matching metadata.

        Args:
            media_path: Path to the orphaned media file
            reason: Human-readable reason for the failure
            context: Additional context information (file_size, etc.)
        """
        if context is None:
            context = {}

        # Add file size if not provided
        if "file_size" not in context and media_path.exists():
            try:
                context["file_size"] = media_path.stat().st_size
            except Exception as e:
                logger.debug(f"Size failed: {short_path(media_path)}: {e}")

        entry = {
            "file_path": str(media_path),
            "reason": reason,
            "context": context,
        }

        self.orphaned_media.append(entry)

    def add_orphaned_metadata(
        self,
        metadata_entry: Dict[str, Any],
        reason: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Track metadata that references a missing media file.

        Args:
            metadata_entry: The metadata entry (dict/JSON object)
            reason: Human-readable reason for the failure
            context: Additional context information (expected_path, etc.)
        """
        if context is None:
            context = {}

        entry = {
            "metadata_entry": metadata_entry,
            "reason": reason,
            "context": context,
        }

        self.orphaned_metadata.append(entry)

    def add_processing_failure(
        self,
        media_path: Path,
        metadata: Optional[Dict[str, Any]],
        reason: str,
        error_details: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Track a media file that failed during processing.

        Args:
            media_path: Path to the media file that failed
            metadata: Associated metadata
            reason: Human-readable reason for the failure
            error_details: Detailed error message/traceback
            context: Additional context information
        """
        if context is None:
            context = {}

        entry = {
            "file_path": str(media_path),
            "metadata": metadata,
            "reason": reason,
            "error_details": error_details,
            "context": context,
        }

        self.processing_failures.append(entry)

    def add_failed_copy(self, failed: FailedCopy) -> None:
        """
        Track a file of the export that could not be written to the output.

        Unlike processing failures, which are about files in the output, this is about
        the original. So it is copied to issues/, and never moved.

        Args:
            failed: The original and what went wrong
        """
        self.failed_copies.append(
            {
                "file_path": failed.source,
                "reason": failed.reason,
                "error_details": failed.error,
                "context": {"other_copies": list(failed.other_copies)},
            }
        )

    def add_export_failure(
        self,
        reason: str,
        error_details: str = "",
        context: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Track an export-level failure (e.g., empty export).

        Args:
            reason: Human-readable reason for the failure
            error_details: Additional error details or stacktrace
            context: Additional context information
        """
        if context is None:
            context = {}

        entry = {
            "reason": reason,
            "error_details": error_details,
            "context": context,
        }

        self.export_failures.append(entry)

    def has_failures(self) -> bool:
        return bool(
            self.orphaned_media
            or self.orphaned_metadata
            or self.processing_failures
            or self.failed_copies
            or self.export_failures
        )

    def get_summary(self) -> Dict[str, int]:
        """
        Get summary statistics of tracked failures.

        Returns:
            Dict with counts of each failure type
        """
        failed_matching = len(self.orphaned_media) + len(self.orphaned_metadata)
        return {
            "total_failures": failed_matching
            + len(self.processing_failures)
            + len(self.failed_copies)
            + len(self.export_failures),
            "failed_matching": failed_matching,
            "failed_processing": len(self.processing_failures),
            "failed_copies": len(self.failed_copies),
            "export_failures": len(self.export_failures),
        }

    def _relative_path(self, full_path: str) -> str:
        """
        Convert a full path to a relative path from the export directory.

        Args:
            full_path: Full absolute path to a file

        Returns:
            Path relative to export directory, or export dir name + path
        """
        try:
            export_path = Path(self.export_directory)
            file_path = Path(full_path)
            # Try to get relative path from export directory's parent
            # so we include the export directory name itself
            if export_path.parent in file_path.parents or file_path.is_relative_to(
                export_path.parent
            ):
                return str(file_path.relative_to(export_path.parent))
            # Fallback: just use export dir name + relative path
            if file_path.is_relative_to(export_path):
                return f"{export_path.name}/{file_path.relative_to(export_path)}"
            return str(file_path)
        except (ValueError, TypeError):
            return str(full_path)

    def log_tracking_summary(self) -> None:
        """
        Log a grouped summary of all tracked failures.

        Instead of logging each failure individually, this logs counts
        and sample file paths for each category.
        """
        if not self.has_failures():
            return

        if self.orphaned_metadata:
            logger.debug(
                f"Tracked {len(self.orphaned_metadata)} orphaned metadata entries"
            )

        if self.orphaned_media:
            # Group by reason and show counts
            reasons_to_paths: Dict[str, List[str]] = {}
            for entry in self.orphaned_media:
                reason = entry.get("reason", "unknown")
                rel_path = self._relative_path(entry["file_path"])
                if reason not in reasons_to_paths:
                    reasons_to_paths[reason] = []
                reasons_to_paths[reason].append(rel_path)

            for reason, paths in reasons_to_paths.items():
                if len(paths) <= 3:
                    # Show all paths if 3 or fewer
                    paths_str = ", ".join(paths)
                    logger.debug(
                        f"Tracked {len(paths)} orphaned media ({reason}): {paths_str}"
                    )
                else:
                    # Show count and first few examples
                    samples = ", ".join(paths[:2])
                    logger.debug(
                        f"Tracked {len(paths)} orphaned media ({reason}), e.g.: {samples}"
                    )

        if self.processing_failures:
            # Group by reason and show counts
            reasons_to_paths: Dict[str, List[str]] = {}
            for entry in self.processing_failures:
                reason = entry.get("reason", "unknown")
                rel_path = self._relative_path(entry["file_path"])
                if reason not in reasons_to_paths:
                    reasons_to_paths[reason] = []
                reasons_to_paths[reason].append(rel_path)

            for reason, paths in reasons_to_paths.items():
                if len(paths) <= 3:
                    paths_str = ", ".join(paths)
                    logger.debug(
                        f"Tracked {len(paths)} processing failures ({reason}): {paths_str}"
                    )
                else:
                    samples = ", ".join(paths[:2])
                    logger.debug(
                        f"Tracked {len(paths)} processing failures ({reason}), e.g.: {samples}"
                    )

        if self.failed_copies:
            logger.debug(f"Tracked {len(self.failed_copies)} failed copies")

        if self.export_failures:
            reason_counts: Dict[str, int] = {}
            for entry in self.export_failures:
                reason = entry.get("reason", "unknown")
                reason_counts[reason] = reason_counts.get(reason, 0) + 1
            for reason, count in reason_counts.items():
                logger.debug(f"Tracked {count} export-level failures ({reason})")

    def generate_report(self) -> Dict[str, Any]:
        """
        Generate a comprehensive failure report.

        Returns:
            Dict containing all failure information
        """
        return {
            "processor_name": self.processor_name,
            "export_directory": self.export_directory,
            "timestamp": self.timestamp,
            "summary": self.get_summary(),
            "failed_matching": {
                "orphaned_media": self.orphaned_media,
                "orphaned_metadata": self.orphaned_metadata,
            },
            "failed_processing": self.processing_failures,
            "failed_copies": self.failed_copies,
            "export_failures": self.export_failures,
        }

    def move_processing_failures(self, output_dir: Path) -> None:
        """
        Move processing failure outputs into issues/failed-processing/.

        Ensures failed outputs are not mixed with successful outputs.

        Args:
            output_dir: Processor output directory (e.g., {base}/Google Photos/)
        """
        if not self.processing_failures:
            return

        dest_dir = output_dir / "issues" / "failed-processing"
        dest_dir.mkdir(parents=True, exist_ok=True)

        moved_count = 0
        for entry in self.processing_failures:
            source_path = Path(entry["file_path"])
            context = entry.setdefault("context", {})
            if "moved_to" in context:
                continue

            if not source_path.exists():
                context["move_error"] = "Source file not found"
                continue

            try:
                dest_path = _find_name(
                    dest_dir / source_path.name,
                    lambda path: filecmp.cmp(source_path, path, shallow=False),
                )
                shutil.move(str(source_path), dest_path)
                note_moved({str(source_path): str(dest_path)})
                context["moved_to"] = str(dest_path.relative_to(output_dir))
                moved_count += 1
            except Exception as e:
                logger.error(f"Failed to move processing failure {source_path}: {e}")
                context["move_error"] = str(e)

        logger.info(
            f"Moved {moved_count}/{len(self.processing_failures)} failed outputs to {dest_dir}"
        )

    def copy_orphaned_media(self, output_dir: Path) -> None:
        """
        Copy orphaned media files to the failed-matching directory.

        Preserves original filenames.

        Args:
            output_dir: Processor output directory (e.g., {base}/Google Photos/)
        """
        if not self.orphaned_media:
            return

        dest_dir = output_dir / "issues" / "failed-matching" / "media"
        logger.info(f"Copying {len(self.orphaned_media)} orphaned media files...")
        copied_count = copy_to_issues(self.orphaned_media, output_dir, dest_dir)
        logger.info(
            f"Copied {copied_count}/{len(self.orphaned_media)} orphaned media files"
        )

    def copy_failed_copies(self, output_dir: Path) -> None:
        """
        Copy originals that could not be processed to issues/failed-processing/.

        That can work even though the first try did not, such as after a full disk.

        Args:
            output_dir: Processor output directory (e.g., {base}/Google Photos/)
        """
        if self.failed_copies:
            copy_to_issues(
                self.failed_copies,
                output_dir,
                output_dir / "issues" / "failed-processing",
            )

    def save_orphaned_metadata(self, output_dir: Path) -> None:
        """
        Save orphaned metadata entries as individual JSON files.

        Args:
            output_dir: Processor output directory (e.g., {base}/Google Photos/)
        """
        if not self.orphaned_metadata:
            return

        # Create destination directory
        dest_dir = output_dir / "issues" / "failed-matching" / "metadata"
        dest_dir.mkdir(parents=True, exist_ok=True)

        logger.info(
            f"Saving {len(self.orphaned_metadata)} orphaned metadata entries..."
        )

        saved_count = 0
        for entry in self.orphaned_metadata:
            # Generate filename from metadata or use a hash of it
            metadata = entry["metadata_entry"]

            # Try to extract a meaningful filename from metadata
            filename = None
            if isinstance(metadata, dict):
                # Try common filename fields
                for field in [
                    "title",
                    "name",
                    "filename",
                    "media_filename",
                    "file_name",
                ]:
                    if field in metadata and metadata[field]:
                        filename = Path(metadata[field]).stem
                        break

            content = json.dumps(metadata, indent=2, ensure_ascii=False, default=str)
            data = content.encode("utf-8", "replace")
            # The order can be another one in the next run, so a number won't do
            if not filename:
                digest = hashlib.sha256(data).hexdigest()[:8]
                filename = f"orphaned_metadata_{digest}"

            # Ensure filename is safe and not too long
            # Max filename length on most filesystems is 255 bytes
            # Reserve space for .json extension and potential counter suffix
            filename = "".join(c if c.isalnum() or c in "-_" else "_" for c in filename)
            if len(filename) > 200:
                filename = filename[:200]

            try:
                # An earlier run may have saved it already
                dest_path = _find_name(
                    dest_dir / f"{filename}.json",
                    lambda path: path.read_bytes() == data,
                )
                dest_path.write_bytes(data)
                entry["context"]["metadata_saved_to"] = str(
                    dest_path.relative_to(output_dir)
                )
                saved_count += 1
            except Exception as e:
                logger.error(f"Failed to save orphaned metadata to {dest_path}: {e}")
                entry["context"]["save_error"] = str(e)

        logger.info(
            f"Saved {saved_count}/{len(self.orphaned_metadata)} orphaned metadata entries"
        )

    def save_report(
        self, output_dir: Path, report_namespace: Optional[str] = None
    ) -> None:
        """
        Save the failure report to a JSON file.

        Args:
            output_dir: Processor output directory (e.g., {base}/Google Photos/)
            report_namespace: Optional namespace for the report filename.
                If provided, the report is saved as failure-report__{namespace}.json.
                Useful for processors processing multiple exports into the same output.
        """
        report_namespace = report_namespace or self.report_namespace
        if not self.has_failures():
            logger.info("No failures to report")
            return

        # Create issues directory
        issues_dir = output_dir / "issues"
        issues_dir.mkdir(parents=True, exist_ok=True)

        report_path = issues_dir / report_file_name(report_namespace)

        try:
            write_report(report_path, self.generate_report())
            logger.info(f"Failure report saved to: {report_path}")
        except Exception as e:
            logger.error(f"Failed to save failure report to {report_path}: {e}")

    def handle_failures(
        self, output_dir: Path, report_namespace: Optional[str] = None
    ) -> None:
        """
        Handle all tracked failures by copying files and generating reports.

        This is a convenience method that:
        1. Logs a grouped summary of tracked failures
        2. Copies orphaned media files
        3. Saves orphaned metadata files
        4. Saves the failure report

        Args:
            output_dir: Processor output directory (e.g., {base}/Google Photos/)
            report_namespace: Optional namespace for the failure report filename.
                If provided, the report is saved as failure-report__{namespace}.json.
                Useful for processors processing multiple exports into the same output.
        """
        output_path = Path(output_dir)
        report_namespace = report_namespace or self.report_namespace
        if not self.has_failures():
            if report_namespace:
                # An earlier run may have had problems that are solved now
                name = report_file_name(report_namespace)
                (output_path / "issues" / name).unlink(missing_ok=True)
            self.is_handled = True
            return

        note_entries(self.generate_report())

        # Log grouped summary of what was tracked
        self.log_tracking_summary()

        logger.info(f"Handling failures for {self.processor_name}...")

        # Copy orphaned media files
        self.copy_orphaned_media(output_path)

        # Copy originals that could not be processed
        self.copy_failed_copies(output_path)

        # Save orphaned metadata
        self.save_orphaned_metadata(output_path)

        # Move failed processing outputs
        self.move_processing_failures(output_path)

        # Save failure report
        self.save_report(output_path, report_namespace=report_namespace)
        self.is_handled = True

        summary = self.get_summary()
        logger.info(
            f"Failure handling complete: {summary['failed_matching']} matching failures, "
            f"{summary['failed_processing']} processing failures, "
            f"{summary['failed_copies']} failed copies, "
            f"{summary['export_failures']} export-level failures"
        )
