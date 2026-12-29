"""Group the failure reports of a run by reason.

The reports hold file names and message text, and some reasons do too. Only the fixed
texts below leave this module.
"""

import json
import logging
import os
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterator, List, Set, Tuple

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
        unmatched_media, missing_media, failed_file or failed_export.
    """
    counts: Counter = Counter()
    processors: Dict[Tuple[str, str], Set[str]] = {}
    for path in _find_reports(output):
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


def count_set_aside(output: Path) -> Dict[str, int]:
    """Count the files that processors made, but took out again because of problems.

    They are in issues/failed-processing, and are never uploaded. The processors count
    them as processed all the same.

    Returns:
        Number of files for each processor that has any.
    """
    counts: Counter = Counter()
    for path in _find_reports(output):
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


def _find_reports(output: Path) -> Iterator[Path]:
    for folder, folders, files in os.walk(output):
        if os.path.basename(folder) == "issues":
            folders.clear()
            for name in files:
                if name.startswith("failure-report") and name.endswith(".json"):
                    yield Path(folder, name)


def _problems(report: Dict[str, Any]) -> Iterator[Tuple[str, str]]:
    matching = report.get("failed_matching", {})
    for kind, entries in (
        ("unmatched_media", matching.get("orphaned_media", [])),
        ("missing_media", matching.get("orphaned_metadata", [])),
        ("failed_file", report.get("failed_processing", [])),
        ("failed_export", report.get("export_failures", [])),
    ):
        for entry in entries:
            yield kind, describe_reason(entry.get("reason"))
