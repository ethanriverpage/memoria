"""Clean up copies of the same photos and videos in Immich."""

import logging
import sqlite3
from pathlib import Path
from typing import Optional

from common.files.scanner import iter_all_files
from common.output.console import console
from common.runs.events import EventSink, report_activity
from common.runs.options import RunResult
from common.upload.copies import (
    CopySearch,
    TrashOffError,
    find_copies,
    move_copies_to_trash,
)
from common.upload.immich_api import ImmichAPIClient, ImmichAPIError
from common.upload.new_files import open_memory

logger = logging.getLogger(__name__)

_LEFT = {
    "other_time": "from another minute",
    "live_photo": "part of a Live Photo",
    "marked": "a favorite, or archived, stacked, edited or rated",
    "other_details": "with a place, camera, rotation, colors or text of their own",
    "not_ready": "not read by Immich yet",
}


def clean_up_copies(
    path: Path,
    url: str,
    key: str,
    threads: int,
    events: EventSink,
    expected: Optional[int] = None,
) -> RunResult:
    """Show how many copies Immich has of the files below a folder, or move them.

    Args:
        path: Processed output that was uploaded, or a folder with several of them.
        url: Immich server URL.
        key: Immich API key.
        threads: Number of threads.
        events: Receives the progress and the numbers.
        expected: Number of copies to move to the trash of Immich. Nothing is moved if
            another number is found, or if this is None.

    Returns:
        The number of copies that can be moved, or that were moved.
    """
    if not path.is_dir():
        logger.error("Processed output directory does not exist: %s", path)
        return RunResult(unit="file", reason="input_not_found")
    client = ImmichAPIClient(url, key)
    moved = 0
    reason = None
    try:
        extensions = set(client.get_media_extensions())
        files = [p for p in iter_all_files(path) if p.suffix.lower() in extensions]
        memory = open_memory(client, url)
        try:
            # No upload may rely on a copy while it is moved
            with (
                report_activity(events, export=None, processor=None),
                memory.exclusive(),
            ):
                search = find_copies(client, memory, files, threads)
                if expected is not None and expected != search.extra:
                    reason = "copies_changed"
                elif expected:
                    store = memory.open_captions()
                    try:
                        moved = move_copies_to_trash(client, search.sets, store)
                    finally:
                        if store:
                            store.close()
        finally:
            memory.close()
    except (ImmichAPIError, ValueError) as e:
        logger.error("Immich could not do this: %s", e)
        reason = "immich_unavailable"
        if isinstance(e, TrashOffError):
            reason = "trash_off"
        elif isinstance(e, ImmichAPIError) and e.status_code in (401, 403):
            reason = "immich_auth_failed"
        return RunResult(unit="file", reason=reason)
    except (OSError, sqlite3.Error) as e:
        logger.error("Could not compare the files: %s", e)
        return RunResult(unit="file", reason="memory_unavailable")

    left = {name: search.left.get(name, 0) for name in _LEFT}
    events.emit(
        "copies_found",
        files=search.files,
        in_immich=search.in_immich,
        extra=search.extra,
        moved=moved,
        left=left,
    )
    _show(search, expected, moved, reason)
    if expected is None or reason:
        return RunResult(
            succeeded=0 if reason else search.extra, unit="file", reason=reason
        )
    return RunResult(succeeded=moved, failed=search.extra - moved, unit="file")


def _show(
    search: CopySearch, expected: Optional[int], moved: int, reason: Optional[str]
) -> None:
    _print(f"Immich has {search.in_immich:,} of {search.files:,} files.")
    _print(
        f"{search.extra:,} are exact copies of {len(search.sets):,} photos and videos "
        "that would stay."
    )
    for name, text in _LEFT.items():
        if search.left.get(name):
            _print(f"{search.left[name]:,} more copies stay: {text}.")
    if reason:
        _print(f"Nothing was moved, as you confirmed {expected:,} copies.")
    elif expected is None:
        if search.extra:
            _print(
                "Nothing was changed. To move them to the trash of Immich, add "
                f"--move-to-trash {search.extra}"
            )
    else:
        _print(f"{moved:,} copies are in the trash of Immich now.")
        if moved < search.extra:
            _print(
                f"{search.extra - moved:,} could not be moved or confirmed. Use "
                "--find-copies again to see what is left."
            )


def _print(text: str) -> None:
    console.print(text, markup=False, highlight=False, soft_wrap=True)
