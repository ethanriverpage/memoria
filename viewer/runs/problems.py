"""Read the failure reports of runs, and group them by reason.

The reports hold file names and message text, and some reasons do too. Only the fixed
texts below leave this module, and list_problem_files() the names of files. Those come
from known fields, and never from whole entries.
"""

import json
import logging
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from common.failures import UNSUPPORTED_TYPE

logger = logging.getLogger(__name__)

OTHER = "Other problem"

# The file is gone, so it can't be moved to the other failed files
_LOST = ("exif_target_missing", "file_missing")

# Start of the reason in the report -> what to show. The first match counts.
REASONS = {
    "Attachment file not found in filesystem": "The attachment is not in the export",
    "CSV references attachment but media file not found": "The attachment is not in "
    "the export",
    "Filename does not match iMazing pattern": "The file name has an unknown format",
    "Unrecognized filename": "The file name has an unknown format",
    "Media file not found": "The media file is not in the export",
    "Metadata exists but no matching media file found": "The media file is not in the "
    "export",
    "Media ID ": "The media file is not in the export",
    "Media file not referenced in iMessage database": "No message refers to this file",
    "Unreadable video not referenced": "The video can't be read, and no message "
    "refers to it",
    "Not matched to any message": "No message refers to this file",
    "No matching entry in metadata.json": "No details were found for this file",
    "No matching metadata found": "No details were found for this file",
    "Metadata file could not be read": "The file with the details can't be read",
    "Missing or unreadable timestamp": "The date is missing or can't be read",
    "Placeholder attachment": "The file was never downloaded from iCloud",
    "Voice message": "Voice messages are not processed",
    "Unsupported file type": "This type isn't supported",
    "Attachment has an unsupported file type": "This type isn't supported",
    "Not accounted for, and it can't be read": "The file can't be read",
    "Not accounted for": "Nothing says what became of this file",
    "folder_unreadable": "The folder can't be read, so files can be missing",
    "channel_unreadable": "The messages of this channel can't be read",
    "source_missing": "The file disappeared during the run",
    "copy_failed": "The file couldn't be read or saved",
    "Download failed: File not found (404)": "The download link has expired",
    "Download failed: Access denied (403)": "The download link has expired",
    "Download failed": "The file could not be downloaded",
    "exif_target_missing": "The new file went missing before details were added",
    "file_missing": "The new file went missing before details were added",
    "format_error": "The file is damaged or has the wrong extension",
    "probe_error": "The video is damaged",
    "exiftool_write_failed": "The details could not be added to the file",
    "video_metadata_remux_failed": "The details could not be added to the video",
    "no_media_files": "The export has no media",
    "overlay_corrupt": "The overlay is damaged",
    "overlay_embed_failed": "The overlay could not be added",
}


# Where reports have the name of a file that is not in the export, best first
_NAMES_IN_CONTEXT = (
    "expected_filename",
    "expected_file",
    "expected_media",
    "expected_path",
    "source_path",
    "base_name",
)
_NAMES_IN_METADATA = ("filename", "attachment", "media_path", "media_id")


def describe_reason(reason: Any) -> str:
    """Return a fixed text for a reason from a report."""
    for start, text in REASONS.items():
        if str(reason).startswith(start):
            return text
    return OTHER


def summarize_problems(output: Path) -> List[Dict[str, Any]]:
    """Count the problems in all failure reports of an output folder.

    Returns:
        Dicts with kind, reason, count and processors, most frequent first. kind is
        unmatched_media, not_accounted, missing_media, failed_file or failed_export.
    """
    counts: Counter = Counter()
    processors: Dict[Tuple[str, str], Set[str]] = {}
    for path in find_reports(output):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            found = list(_problems(report))
            processor = str(report["processor_name"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Reports of a run that is still going can be half written
            logger.warning("A failure report can't be read")
            continue
        for key in found:
            counts[key] += 1
            processors.setdefault(key, set()).add(processor)
    return [
        {
            "kind": kind,
            "reason": reason,
            "count": count,
            "processors": sorted(processors[kind, reason]),
        }
        for (kind, reason), count in sorted(
            counts.items(), key=lambda item: (-item[1], item[0])
        )
    ]


def list_problem_files(output: Path, reason: str) -> Tuple[List[str], int]:
    """List the files behind a problem.

    Args:
        output: Output folder of the run.
        reason: One of the reasons from summarize_problems().

    Returns:
        Tuple of (names, number of files without a known name). Files of the export and
        of the output have their path in there, and all others only their name.
    """
    names: List[str] = []
    unnamed = 0
    for path in find_reports(output):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            roots = [Path(report["export_directory"]), path.parent.parent]
            found = [
                name_file(kind, entry, roots)
                for kind, entry in list_entries(report)
                if kind != "failed_export" and describe_reason(entry.get("reason")) == reason
            ]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            logger.warning("A failure report can't be read")
            continue
        names += filter(None, found)
        unnamed += found.count(None)
    return sorted(names), unnamed


def name_file(kind: str, entry: Dict[str, Any], roots: List[Path]) -> Optional[str]:
    """Return the name of the file that an entry of a report is about."""
    if kind == "failed_export":
        return None
    if kind != "missing_media":
        path = Path(entry["file_path"])
        for root in roots:
            if path.is_absolute() and path.is_relative_to(root):
                return str(path.relative_to(root))
        return path.name or None
    for fields, values in (
        (_NAMES_IN_CONTEXT, entry.get("context")),
        (_NAMES_IN_METADATA, entry.get("metadata_entry")),
    ):
        for field in fields if isinstance(values, dict) else ():
            value = values.get(field)
            # Can be a path from the phone or from Windows
            name = re.split(r"[/\\]", value)[-1] if isinstance(value, str) else ""
            if name:
                return name
    return None


def count_set_aside(output: Path) -> Dict[str, int]:
    """Count the files that processors made, but took out again because of problems.

    They are in issues/failed-processing, and are never uploaded. The processors count
    them as processed all the same.

    Returns:
        Number of files for each processor that has any.
    """
    counts: Counter = Counter()
    for path in find_reports(output):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            files = {
                entry["file_path"]
                for entry in report["failed_processing"]
                if (entry.get("context") or {}).get("moved_to")
                or entry.get("reason") in _LOST
            }
            counts[str(report["processor_name"])] += len(files)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            logger.warning("A failure report can't be read")
    return dict(+counts)


def find_reports(output: Path) -> Iterator[Path]:
    """Yield the failure reports in an output folder."""
    for folder, folders, files in os.walk(output):
        if os.path.basename(folder) == "issues":
            folders.clear()
            for name in files:
                if name.startswith("failure-report") and name.endswith(".json"):
                    yield Path(folder, name)


def _problems(report: Dict[str, Any]) -> Iterator[Tuple[str, str]]:
    for kind, entry in list_entries(report):
        yield kind, describe_reason(entry.get("reason"))


def list_entries(report: Dict[str, Any]) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """Yield the entries of a report with their kind."""
    matching = report.get("failed_matching", {})
    for kind, entries in (
        ("unmatched_media", matching.get("orphaned_media", [])),
        ("missing_media", matching.get("orphaned_metadata", [])),
        ("not_accounted", report.get("not_accounted_for", [])),
        ("failed_file", report.get("failed_processing", [])),
        ("failed_file", report.get("failed_copies", [])),
        ("failed_export", report.get("export_failures", [])),
    ):
        for entry in entries:
            is_unsupported = str(entry.get("reason")).startswith(UNSUPPORTED_TYPE)
            if is_unsupported and kind != "missing_media":
                yield "failed_file", entry  # Nothing is wrong with its details
            else:
                yield kind, entry
