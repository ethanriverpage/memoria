"""Check that nothing in an export was lost without a word.

Every photo, video and voice message has to be in the output, be a duplicate of one that
is, be in issues/ with a reason, or be left out on purpose. All others are reported as
not accounted for. This doesn't need to know what could go wrong, so it also finds the
mistakes that nobody has thought of.
"""

import logging
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import (
    Any,
    Dict,
    Iterator,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Set,
    Tuple,
)

import magic

from common.dedup.hashing import compute_content_hash
from common.failures.outcomes import Outcomes
from common.failures.tracker import (
    UNSUPPORTED_TYPE,
    FailureTracker,
    copy_to_issues,
    report_file_name,
    write_report,
)
from common.files.scanner import HIDDEN_DIR_PREFIXES
from common.files.types import ALL_EXTENSIONS, UNSUPPORTED_EXTENSIONS

logger = logging.getLogger(__name__)

NOT_ACCOUNTED = "Not accounted for"
FOLDER_UNREADABLE = "folder_unreadable"
FILE_UNREADABLE = "Not accounted for, and it can't be read"

# Reasons to leave out a file on purpose
EMOJI = "emoji"
HIDDEN = "hidden"
LINK_PREVIEW = "link_preview"
OTHER_PROGRAM = "other_program"
PAGE_ICON = "page_icon"
PROFILE_PICTURE = "profile_picture"
THUMBNAIL = "thumbnail"
UNUSED_OVERLAY = "unused_overlay"

_THUMBNAIL_FOLDERS = {"@eaDir", "@__thumb", "thumbnails"}
_PROGRAM_FOLDERS = {"Lightroom Catalog"}

# No need to look into these. All others without a media extension are opened
_NOT_MEDIA = {
    ".css",
    ".csv",
    ".db",
    ".db-shm",
    ".db-wal",
    ".eml",
    ".gz",
    ".htm",
    ".html",
    ".ics",
    ".js",
    ".json",
    ".jsonl",
    ".log",
    ".mbox",
    ".md",
    ".pdf",
    ".plist",
    ".sqlite",
    ".tgz",
    ".txt",
    ".vcf",
    ".xml",
    ".zip",
}
# Pictures of websites and programs, rather than photos
_NOT_PHOTOS = {"image/svg+xml", "image/vnd.microsoft.icon", "image/x-icon"}


class CheckResult(NamedTuple):
    """What a check found.

    Attributes:
        unaccounted: Number of files that nothing is known about.
        unreadable_folders: Number of folders that couldn't be listed. The check is
            incomplete if there are any.
        left_out: Number of files that were left out on purpose, for each reason.
    """

    unaccounted: int
    unreadable_folders: int
    left_out: Dict[str, int]


def is_media(path: Path) -> bool:
    """Whether a file is a photo, video or sound, also of an unsupported type."""
    suffix = path.suffix.lower()
    if suffix in ALL_EXTENSIONS or suffix in UNSUPPORTED_EXTENSIONS:
        return True
    if suffix in _NOT_MEDIA:
        return False
    try:
        kind = magic.from_file(str(path), mime=True)
    except Exception as e:  # noqa: BLE001
        logger.debug("Can't tell the type of a file: %s", e)
        return False
    return kind.startswith(("image/", "video/", "audio/")) and kind not in _NOT_PHOTOS


class ExportCheck:
    """Compares what is in an export with what became of it."""

    def __init__(
        self,
        output_dir: Path,
        name: str,
        platform: str,
        export_dir: Path,
    ):
        """Prepare a check. Look at all folders after that, and then finish it.

        Args:
            output_dir: Folder for the user in the output, which gets an issues folder.
            name: Name of the report, the same in every run.
            platform: Shown with the files, such as "Google".
            export_dir: The export.
        """
        self._output_dir = output_dir
        self._name = name
        self._platform = platform
        self._export_dir = export_dir
        self._entries: List[Dict[str, Any]] = []
        self._unreadable: List[Tuple[str, str]] = []
        self._left_out: Counter = Counter()

    def look_at(
        self,
        folder: Path,
        outcomes: Outcomes,
        export: Optional[str] = None,
        copy: bool = True,
        skip: Tuple[Path, ...] = (),
        left_out: Optional[Mapping[Path, str]] = None,
    ) -> None:
        """Go through a folder with files of the export.

        Args:
            folder: The export, or a folder that a part of it was unpacked to.
            outcomes: What became of its files.
            export: Name of the export (default: that of the folder).
            copy: Whether to copy files to issues/. Not worth it if a processor
                failed, as that can be the whole export, which has to be run again.
            skip: Folders to leave out, such as an output folder in the export.
            left_out: Files that are left out on purpose, with the reason. Others are
                recognized by their names.
        """
        export = export or folder.name
        known = outcomes.results()
        reasons = {outcomes.key(p): reason for p, reason in (left_out or {}).items()}
        rest: List[Path] = []
        for path in self._walk(folder, {outcomes.key(p) for p in skip}, outcomes):
            if outcomes.key(path) in known:
                continue
            reason = reasons.get(outcomes.key(path)) or self._why_left_out(
                path.relative_to(folder)
            )
            if path.suffix == ".pluginPayloadAttachment" or is_media(path):
                if reason:
                    self._left_out[reason] += 1
                else:
                    rest.append(path)

        entries = []
        for path, error in self._without_copies(rest, known):
            supported = path.suffix.lower() in ALL_EXTENSIONS
            context: Dict[str, Any] = {"export": export}
            try:
                context["file_size"] = path.stat().st_size
            except OSError:
                pass
            entry: Dict[str, Any] = {
                "file_path": str(path),
                "reason": NOT_ACCOUNTED if supported else UNSUPPORTED_TYPE,
                "context": context,
            }
            if error:
                entry.update(reason=FILE_UNREADABLE, error_details=error)
            entries.append(entry)
        if entries and copy:
            copy_to_issues(
                entries,
                self._output_dir,
                self._output_dir / "issues" / "not-accounted-for",
            )
        self._entries += entries

    def finish(self) -> CheckResult:
        """Write the report, or delete that of an earlier run if all is well now."""
        report_path = (
            self._output_dir / "issues" / report_file_name(f"check_{self._name}")
        )
        result = CheckResult(
            len(self._entries), len(self._unreadable), dict(self._left_out)
        )
        for reason, count in sorted(self._left_out.items()):
            logger.info("Left out on purpose (%s): %d", reason, count)
        if not self._entries and not self._unreadable:
            report_path.unlink(missing_ok=True)
            if not self._left_out:
                logger.info("Every media file of the export is accounted for")
            return result

        tracker = FailureTracker(self._platform, str(self._export_dir))
        for folder, error in self._unreadable:
            tracker.add_export_failure(FOLDER_UNREADABLE, error, {"folder": folder})
        report = tracker.generate_report()
        report["not_accounted_for"] = self._entries
        report["left_out"] = dict(self._left_out)
        report["summary"]["not_accounted_for"] = len(self._entries)
        report["summary"]["total_failures"] += len(self._entries)
        write_report(report_path, report)
        if self._entries:
            logger.warning(
                "%d media file(s) of the export are not accounted for. See %s",
                len(self._entries),
                report_path,
            )
        if self._unreadable:
            logger.warning(
                "%d folder(s) of the export can't be read, so files can be missing",
                len(self._unreadable),
            )
        return result

    def _walk(self, folder: Path, skip: Set[str], outcomes: Outcomes) -> Iterator[Path]:
        def on_error(error: OSError) -> None:
            path = Path(error.filename or folder)
            relative = path.relative_to(folder) if path != folder else Path(".")
            self._unreadable.append((str(relative), error.strerror or str(error)))

        for root, folders, files in os.walk(folder, onerror=on_error):
            folders[:] = sorted(
                name
                for name in folders
                if not skip or outcomes.key(os.path.join(root, name)) not in skip
            )
            for name in sorted(files):
                yield Path(root, name)

    def _why_left_out(self, path: Path) -> Optional[str]:
        """Return why a file is left out on purpose, or None if it shouldn't be."""
        name = path.name.lower()
        folders = set(path.parts[:-1])
        if folders & _THUMBNAIL_FOLDERS or path.name.startswith("SYNOFILE_THUMB_"):
            return THUMBNAIL
        if folders & _PROGRAM_FOLDERS:
            return OTHER_PROGRAM
        if any(part.startswith(HIDDEN_DIR_PREFIXES) for part in path.parts):
            return HIDDEN
        if name.endswith(".pluginpayloadattachment"):
            return LINK_PREVIEW
        if self._platform == "Snapchat":
            if "thumbnail" in name:
                return THUMBNAIL
            if "overlay" in name or "overlays" in folders:
                return UNUSED_OVERLAY
        if self._platform == "Instagram" and path.parts[-2:] == (
            "files",
            "Instagram-Logo.png",
        ):
            return PAGE_ICON
        if self._platform == "Discord" and path.parts[-2:-1] == ("Account",):
            return PROFILE_PICTURE  # The rest of the export is about messages
        return None

    @staticmethod
    def _without_copies(
        paths: List[Path], known: Dict[str, str]
    ) -> List[Tuple[Path, Optional[str]]]:
        """Leave out files with the same content as one that has an outcome.

        Returns:
            The others, and why they can't be read if they can't
        """
        if not paths:
            return []
        by_size: Dict[int, List[str]] = defaultdict(list)
        for source in known:
            try:
                by_size[os.path.getsize(source)].append(source)
            except OSError:
                continue
        hashes: Dict[int, Set[str]] = {}
        rest: List[Tuple[Path, Optional[str]]] = []
        for path in paths:
            try:
                size = path.stat().st_size
                content = compute_content_hash(path)
            except OSError as e:
                rest.append((path, e.strerror or str(e)))
                continue
            if size not in hashes:
                hashes[size] = set()
                for source in by_size.get(size, []):
                    try:
                        hashes[size].add(compute_content_hash(source))
                    except OSError:
                        continue
            if content not in hashes[size]:
                rest.append((path, None))
        return rest
