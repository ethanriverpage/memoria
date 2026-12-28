#!/usr/bin/env python3
"""Copy the Messages data of a Mac into a folder that Memoria can process.

    python3 standalone/export_imessage_mac.py --device mac --dest ~/exports

creates ~/exports/imessage-mac-YYYYMMDD with chat.db and Attachments/.

Compared with copying ~/Library/Messages by hand, this:
- counts photos, videos and audio that aren't on this Mac, and stops if there are any
- takes a consistent copy of the database, even while Messages is open
- names the folder the way Memoria expects
- checks that every file was copied

Only reads from the Messages folder. Prints counts, never names or message contents.
Needs nothing but Python 3.9 or later, so it runs without Memoria's requirements.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path, PurePosixPath

DEFAULT_SOURCE = Path("~/Library/Messages")
DB_PREFIX = "~/Library/Messages/"
TRANSFER_COMPLETE = 5

# Same as in common/files/types.py, which can't be imported without Memoria's
# requirements. A test compares them.
MEDIA_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".tiff", ".tif",
    ".dng", ".avif", ".bmp",
    ".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v",
    ".mp3", ".wav", ".m4a", ".aac", ".caf",
}  # fmt: skip
CONTAINER_EXTENSIONS = {".mp4", ".mov", ".m4v"}

# The same joins as Memoria's processor, but with every transfer state
ATTACHMENTS_QUERY = """
SELECT DISTINCT a.ROWID, a.filename, a.transfer_name, a.transfer_state
FROM attachment a
JOIN message_attachment_join maj ON a.ROWID = maj.attachment_id
JOIN message m ON maj.message_id = m.ROWID
JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
JOIN chat c ON cmj.chat_id = c.ROWID
"""


class ExportError(Exception):
    """A problem to show to the user, without a traceback."""


@dataclass
class Audit:
    """What the database says about media attachments, compared with the disk."""

    ready: int = 0
    not_downloaded: int = 0
    file_missing: int = 0
    not_marked: int = 0
    placeholders: int = 0
    folders: set[str] = field(default_factory=lambda: {"Attachments"})

    @property
    def missing(self) -> int:
        return self.not_downloaded + self.file_missing


def device_name(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise argparse.ArgumentTypeError(
            "use only letters, digits and underscores, for example m3_mbp"
        )
    return value


def check_source(source: Path) -> None:
    """Make sure the Messages folder is there and readable."""
    try:
        names = os.listdir(source)
    except PermissionError:
        raise ExportError(
            f"macOS doesn't allow reading {source}.\n"
            "Give your terminal app Full Disk Access in System Settings > "
            "Privacy & Security, then reopen it."
        ) from None
    except (FileNotFoundError, NotADirectoryError):
        raise ExportError(f"There is no Messages folder at {source}.") from None
    for name in ("chat.db", "Attachments"):
        if name not in names:
            raise ExportError(f"{source} has no {name}.")


def back_up_database(source: Path, target: Path) -> None:
    """Copy the database, including changes that are still in its WAL file."""
    try:
        with (
            closing(
                sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
            ) as src,
            closing(sqlite3.connect(target)) as dst,
        ):
            src.backup(dst)
            # Leaves a single file, which also opens from a read-only disk
            dst.execute("PRAGMA journal_mode=DELETE")
            result = dst.execute("PRAGMA quick_check").fetchone()[0]
    except sqlite3.Error as e:
        raise ExportError(f"Couldn't copy the database: {e}") from None
    if result != "ok":
        raise ExportError("The copy of the database is damaged. Nothing was exported.")


def relative_path(filename: str | None) -> PurePosixPath | None:
    """Path inside the Messages folder, or None if the file is somewhere else."""
    if not filename or not filename.startswith(DB_PREFIX):
        return None
    path = PurePosixPath(filename[len(DB_PREFIX) :])
    if path.is_absolute() or ".." in path.parts or len(path.parts) < 2:
        return None
    return path


def looks_like_placeholder(path: Path) -> bool:
    """Whether a video lacks the marker that Memoria looks for first."""
    if path.suffix.lower() not in CONTAINER_EXTENSIONS:
        return False
    with path.open("rb") as f:
        return b"ftyp" not in f.read(64 * 1024)


def audit_attachments(database: Path, source: Path) -> Audit:
    """Count the media attachments that Memoria would and wouldn't find."""
    audit = Audit()
    try:
        with closing(sqlite3.connect(database)) as conn:
            rows = conn.execute(ATTACHMENTS_QUERY).fetchall()
    except sqlite3.Error as e:
        raise ExportError(
            f"Couldn't read the attachments in the database: {e}"
        ) from None

    for _, filename, transfer_name, state in rows:
        name = filename or transfer_name or ""
        if os.path.splitext(name)[1].lower() not in MEDIA_EXTENSIONS:
            continue
        relative = relative_path(filename)
        on_disk = relative is not None and (source / relative).is_file()
        if on_disk:
            audit.folders.add(relative.parts[0])
            if state != TRANSFER_COMPLETE:
                audit.not_marked += 1
            elif looks_like_placeholder(source / relative):
                audit.placeholders += 1
            else:
                audit.ready += 1
        elif state == TRANSFER_COMPLETE:
            audit.file_missing += 1
        else:
            audit.not_downloaded += 1
    return audit


def print_audit(audit: Audit) -> None:
    print("Photos, videos and audio in your messages:")
    print(f"  {audit.ready:>8,}  ready to export")
    print(f"  {audit.not_downloaded:>8,}  not downloaded")
    print(f"  {audit.file_missing:>8,}  marked as downloaded, but not on this Mac")
    if audit.placeholders:
        print(f"  {audit.placeholders:>8,}  videos that may be iCloud placeholders")
    if audit.not_marked:
        print(
            f"  {audit.not_marked:>8,}  on this Mac, but not marked as downloaded "
            "(Memoria skips these)"
        )


def file_sizes(folder: Path) -> dict[str, int]:
    """Size of every file in a folder, by relative path."""

    def fail(error: OSError) -> None:
        raise error

    sizes = {}
    for root, _, files in os.walk(folder, onerror=fail):
        for name in files:
            path = Path(root, name)
            sizes[path.relative_to(folder).as_posix()] = path.lstat().st_size
    return sizes


def copy_folder(source: Path, target: Path) -> None:
    """Copy a folder and check the copy."""
    expected = file_sizes(source)
    if sys.platform == "darwin":
        # -c clones on APFS, which takes no extra space, and copies elsewhere
        result = subprocess.run(
            ["/bin/cp", "-Rpc", str(source), str(target)],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
        )
        if result.returncode:
            # The part after the last colon is the reason. The rest has file names
            reasons = {
                line.rsplit(": ", 1)[-1]
                for line in result.stderr.splitlines()
                if ": " in line
            }
            raise ExportError(
                f"Copying {source.name} failed: "
                f"{', '.join(sorted(reasons)) or 'unknown reason'}"
            )
    else:
        try:
            shutil.copytree(source, target, symlinks=True)
        except shutil.Error as e:
            raise ExportError(
                f"Copying {source.name} failed for {len(e.args[0]):,} files."
            ) from None

    copied = file_sizes(target)
    wrong = sum(copied.get(name) != size for name, size in expected.items())
    if wrong:
        raise ExportError(
            f"{wrong:,} files in {source.name} are missing or different in the copy. "
            "Quit Messages and try again."
        )


def export_messages(
    source: Path, dest: Path, device: str, day: date, allow_missing: bool = False
) -> Path:
    """Create the export folder.

    Works in a hidden folder that gets its real name at the end, so there is never an
    incomplete export that looks finished.
    """
    check_source(source)
    if dest.resolve().is_relative_to(source.resolve()):
        raise ExportError("Choose a destination outside the Messages folder.")
    final = dest / f"imessage-{device}-{day:%Y%m%d}"
    if final.exists():
        raise ExportError(
            f"{final} already exists. Move it away or use another --dest."
        )

    dest.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".imessage-export-", dir=dest))
    try:
        print("Copying the database...")
        back_up_database(source / "chat.db", work / "chat.db")

        audit = audit_attachments(work / "chat.db", source)
        print_audit(audit)
        if audit.missing and not allow_missing:
            raise ExportError(
                f"{audit.missing:,} attachments aren't on this Mac, so nothing was "
                "exported.\n"
                "In System Settings, click your name, go to iCloud > Messages and start "
                "Download Attachments. Try again when it says All Downloaded.\n"
                "If some can't be downloaded any more, add --allow-missing to export "
                "without them."
            )

        print("Copying attachments...")
        for name in sorted(audit.folders):
            copy_folder(source / name, work / name)
        work.rename(final)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return final


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Copy this Mac's Messages data into a folder for Memoria."
    )
    parser.add_argument(
        "--dest", type=Path, required=True, help="folder to create the export in"
    )
    parser.add_argument(
        "--device",
        type=device_name,
        default="mac",
        help="name for this Mac in file and album names (default: mac)",
    )
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="export even if some attachments aren't on this Mac",
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help="Messages folder (default: ~/Library/Messages)",
    )
    args = parser.parse_args(argv)
    dest = args.dest.expanduser()

    try:
        export = export_messages(
            args.source.expanduser(),
            dest,
            args.device,
            date.today(),
            args.allow_missing,
        )
    except (ExportError, OSError) as e:
        # An OSError would show a path, which can have the name of an attachment
        message = (
            str(e) if isinstance(e, ExportError) else e.strerror or "unknown reason"
        )
        print(f"Error: {message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped. Nothing was exported.", file=sys.stderr)
        return 130

    print(f"Done: {export}")
    if not (dest / "contacts.vcf").exists():
        print(
            "For names instead of phone numbers, export your contacts as a vCard to "
            f"{export / 'contacts.vcf'}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
