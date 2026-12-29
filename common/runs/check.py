"""Check that everything processed output should have uploaded is in Immich."""

import json
import logging
import os
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional

from common.output.console import console
from common.runs.events import EventSink, report_activity
from common.runs.options import RunResult
from common.runs.uploads import is_processed_output, list_upload_groups
from common.upload.archive_check import ArchiveCheck, ArchiveChecker
from common.upload.immich_api import ImmichAPIError

logger = logging.getLogger(__name__)

_REASONS = {
    "files_unreadable": "some files or folders can't be read",
    "immich_auth_failed": "Immich refused the key, or the key lacks a permission",
    "immich_unavailable": "Immich gave no complete answer",
    "memory_unavailable": "the list of earlier uploads can't be read",
    "nothing_to_check": "there are no files to upload",
    "output_unreadable": "the folder can't be read",
}


def check_uploaded(
    path: Path,
    url: str,
    key: str,
    threads: int,
    events: EventSink,
    names_file: Optional[Path] = None,
) -> RunResult:
    """Check processed output, or every output in a folder. Changes nothing.

    Args:
        path: Processed output, or a folder with several of them.
        url: Immich server URL.
        key: Immich API key.
        threads: Number of threads.
        events: Receives the progress and the results.
        names_file: File that gets the names of files that weren't found, as JSON. The
            events never have them.

    Returns:
        The number of files that are in Immich, and of those that are missing or could
        not be checked.
    """
    if not path.is_dir():
        logger.error("Processed output directory does not exist: %s", path)
        return RunResult(unit="file", reason="input_not_found")
    try:
        outputs = [path] if is_processed_output(path) else _find_outputs(path)
    except OSError as e:
        logger.error("Can't read %s: %s", path, e)
        return RunResult(unit="file", reason="output_unreadable")
    if not outputs:
        logger.error("There is no processed output in %s", path)
        return RunResult(unit="file", reason="nothing_to_check")

    checker = ArchiveChecker(url, key, threads)
    result = RunResult(unit="file")
    names: Dict[str, Dict[str, List[str]]] = {}
    is_empty = True
    for output in outputs:
        check: Optional[ArchiveCheck] = None
        with report_activity(events, export=None, processor=None):
            try:
                check = _check_output(checker, output)
                reason = "files_unreadable" if check.unreadable else None
            except ImmichAPIError as e:
                logger.error("Immich could not say which files it has: %s", e)
                refused = e.status_code in (401, 403)
                reason = "immich_auth_failed" if refused else "immich_unavailable"
            except sqlite3.Error as e:
                logger.error("Can't read the list of uploads: %s", e)
                reason = "memory_unavailable"
            except ValueError as e:
                logger.error("The address of Immich can't be used: %s", e)
                reason = "immich_unavailable"
            except OSError as e:
                logger.error("Can't check %s: %s", output, e)
                reason = "output_unreadable"
        if check:
            names[output.name] = _list_names(output, check)
        if check and not check.files:
            reason = "nothing_to_check"
        status = "unchecked" if reason else "complete"
        # Before the event: whoever reads that can rely on the names
        if names_file:
            _write_names(names_file, names)
        if check and check.missing:
            status = "missing"
        events.emit(
            "output_checked",
            output=output.name,
            status=status,
            reason=reason,
            **(check.counts() if check else {}),
        )
        _show(output, status, reason, check)
        if check:
            is_empty = is_empty and not check.files
            result.succeeded += check.found
            result.failed += len(check.missing) + len(check.unreadable)
        else:
            is_empty = False
            result.reason = result.reason or reason
    if is_empty:
        result.reason = "nothing_to_check"
    return result


def _find_outputs(path: Path) -> List[Path]:
    """List the processed outputs in a folder, and say what isn't one."""
    folders = sorted(p for p in path.iterdir() if p.is_dir() and p.name[0] != ".")
    outputs = [p for p in folders if is_processed_output(p)]
    for other in folders:
        if other not in outputs:
            _print(f"{other.name}: skipped, as it isn't processed output")
    return outputs


def _check_output(checker: ArchiveChecker, output: Path) -> ArchiveCheck:
    unreadable: List[Path] = []

    def note(error: OSError) -> None:
        unreadable.append(Path(error.filename or output))

    check = checker.check(list_upload_groups(output, on_error=note))
    check.unreadable += unreadable
    return check


def _list_names(output: Path, check: ArchiveCheck) -> Dict[str, List[str]]:
    """Return the paths in the output of files that need attention."""
    return {
        kind: sorted(os.path.relpath(path, output) for path in paths)
        for kind, paths in (
            ("missing", check.missing),
            ("unreadable", check.unreadable),
            ("not_in_album", check.not_in_album),
        )
    }


def _write_names(path: Path, names: Dict[str, Dict[str, List[str]]]) -> None:
    try:
        # Only for the user, as the names can say a lot
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        with os.fdopen(os.open(path, flags, 0o600), "w", encoding="ascii") as f:
            json.dump(names, f)
    except OSError as e:
        logger.error("Can't write the names of the files: %s", e)


def _show(
    output: Path, status: str, reason: Optional[str], check: Optional[ArchiveCheck]
) -> None:
    """Print the result, and the names of files with -v."""
    if check is None or not check.files:
        _print(f"{output.name}: couldn't check, as {_REASONS[reason or '']}")
        return
    parts = [
        f"{check.found:,} found",
        f"{len(check.missing):,} missing",
        f"{check.in_trash:,} in the trash",
        f"{check.unsupported:,} of a type that Immich doesn't take",
        f"{len(check.unreadable):,} couldn't be checked",
    ]
    _print(f"{output.name}: {', '.join(parts)}")
    if check.not_in_album:
        _print(f"{output.name}: {len(check.not_in_album):,} found, but not in the album")
    if check.album_unknown:
        _print(
            f"{output.name}: the album of {check.album_unknown:,} files wasn't checked, "
            "as their exports were processed together"
        )
    for label, paths in (
        ("Missing", check.missing),
        ("Couldn't be checked", check.unreadable),
        ("Not in the album", check.not_in_album),
    ):
        for path in paths:
            name = os.path.relpath(path, output)
            # File names can look like markup
            logger.info("%s: %s", label, name, extra={"markup": False})


def _print(text: str) -> None:
    console.print(text, markup=False, highlight=False, soft_wrap=True)
