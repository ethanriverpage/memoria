"""The part of a run that adds messages to the site.

It is a process of its own, so it goes on if the site stops. The site follows it through
a small file. On Windows it is a thread of the site instead.
"""

import argparse
import json
import logging
import os
import signal
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import viewer.processors  # noqa: F401  # Registers them
from common.runs.options import new_run_id
from viewer.db import get_db_path
from viewer.db.enums import ImportStatus
from viewer.db.models import ImportLog
from viewer.locks import Locked, database_job
from viewer.pipeline.coordinator import ImportCoordinator
from viewer.pipeline.history import ImportHistoryManager
from viewer.pipeline.instagram_import import REPAIR_NEEDED
from viewer.private import make_private_file
from viewer.runs import store as states

logger = logging.getLogger(__name__)

JOB = "import"  # For others that want to change the messages meanwhile
STATUS_FILE = "messages.json"
_LOG_FILE = "messages.log"
_SECONDS = 0.5

_STATES = {
    ImportStatus.COMPLETED: states.SUCCEEDED,
    ImportStatus.CANCELLED: states.CANCELLED,
    ImportStatus.FAILED: states.FAILED,
}


def summarize(log: ImportLog) -> Dict[str, Any]:
    """Return what an import did, for the site."""
    return {
        "added": log.messages_added,
        "skipped": log.messages_skipped,
        "failed": log.messages_failed,
        "contacts_added": log.contacts_created,
        "contacts_updated": log.contacts_merged,
        "error": log.error_message,
    }


def end_state(status: ImportStatus) -> str:
    """Return the state of a run for the status of an import that is over."""
    return _STATES.get(status, states.INTERRUPTED)


def read_status(folder: Path) -> Dict[str, Any]:
    """Return what an import wrote last. Empty if it has not started."""
    try:
        return json.loads((folder / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_status(folder: Path, **values: Any) -> None:
    temporary = folder / f"{STATUS_FILE}.tmp"
    make_private_file(temporary)
    temporary.write_text(json.dumps(values), encoding="utf-8")
    os.replace(temporary, folder / STATUS_FILE)  # Never half written for the site


def add_messages(
    run_id: str,
    folder: Path,
    root: Path,
    paths: List[str],
    replace: bool,
    cancelled: threading.Event,
) -> str:
    """Add messages and contacts to the site, and say how that goes.

    Args:
        run_id: ID of the run, also for the history of imports.
        folder: Folder of the run. Gets the status.
        root: Folder that the exports are in.
        paths: Exports, or files with contacts, as the site lists them.
        replace: Delete all messages first.
        cancelled: Set it to stop. Messages that were added stay, and are complete.

    Returns:
        State of the import, as for runs
    """
    log = ImportLog(id=run_id, status=ImportStatus.CANCELLED)
    _write_status(folder, state=states.RUNNING, phase="waiting")
    try:
        with _wait_for_database(cancelled):
            if not cancelled.is_set():
                coordinator = ImportCoordinator(import_root=root)
                with _report(coordinator, folder, cancelled):
                    log = coordinator.run(
                        full_reimport=replace,
                        on_progress=lambda _: _cancel_if(coordinator, cancelled),
                        export_paths=paths,
                        import_id=run_id,
                    )
    except Exception as e:
        logger.exception("The import failed")
        log.status, log.error_message = ImportStatus.FAILED, str(e)
    state = end_state(log.status)
    reason = None
    if state == states.FAILED:
        needs_repair = REPAIR_NEEDED in (log.error_message or "")
        reason = "repair_needed" if needs_repair else "import_failed"
    elif (
        state == states.SUCCEEDED and not log.export_paths and not _has_contacts(paths)
    ):
        state, reason = states.FAILED, "export_unavailable"
    _write_status(folder, state=state, reason=reason, result=summarize(log))
    return state


def _has_contacts(paths: List[str]) -> bool:
    return any(Path(path).is_file() for path in paths)


def _cancel_if(coordinator: ImportCoordinator, cancelled: threading.Event) -> None:
    if cancelled.is_set():
        coordinator.cancel()


@contextmanager
def _wait_for_database(cancelled: threading.Event) -> Iterator[None]:
    """Reserve the messages, once no other job changes them or the wait is cancelled."""
    while not cancelled.is_set():
        job = database_job(get_db_path(), JOB)
        try:
            job.__enter__()
        except Locked:
            cancelled.wait(_SECONDS)
            continue
        try:
            yield
        finally:
            job.__exit__(None, None, None)
        return
    yield


@contextmanager
def _report(
    coordinator: ImportCoordinator, folder: Path, cancelled: threading.Event
) -> Iterator[None]:
    """Write how far an import is, until it is over."""
    done = threading.Event()

    def report() -> None:
        while not done.wait(_SECONDS):
            _cancel_if(coordinator, cancelled)
            now = coordinator.get_status()
            try:
                _write_status(
                    folder,
                    state=states.RUNNING,
                    phase=now.phase,
                    platform=now.current_platform,
                    done=now.messages_processed,
                    total=now.messages_total,
                    added=now.messages_added,
                )
            except OSError:  # Such as a full disk. The import matters more
                logger.warning("Can't write the status of the import")

    thread = threading.Thread(target=report, name="import-status", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


class ImportThread:
    """An import in a thread of the site, which looks like a process to the manager."""

    def __init__(self, *arguments: Any):
        self._cancelled = threading.Event()
        self._thread = threading.Thread(
            target=add_messages, args=(*arguments, self._cancelled), name="import"
        )
        self._thread.start()

    def poll(self) -> Optional[int]:
        return None if self._thread.is_alive() else 0

    def cancel(self, wait: bool = False) -> None:
        self._cancelled.set()
        if wait:
            self._thread.join()


def main(argv: List[str]) -> int:
    """Entry point of the process. The site starts it, in the folder of the run."""
    parser = argparse.ArgumentParser(prog="memoria import-messages")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args(argv)
    os.environ["DATABASE_PATH"] = str(args.database)
    folder = Path.cwd()

    make_private_file(folder / _LOG_FILE)
    logging.basicConfig(
        filename=folder / _LOG_FILE,
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cancelled = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: cancelled.set())
    state = add_messages(
        new_run_id(), folder, args.root, args.paths, args.replace, cancelled
    )
    return int(state != states.SUCCEEDED)


def close_log(run_id: str, state: str, error: Optional[str]) -> None:
    """Say in the history of imports how one ended that couldn't do it itself."""
    history = ImportHistoryManager()
    log = history.get_log(run_id)
    if log and log.completed_at is None:
        log.status = (
            ImportStatus.CANCELLED if state == states.CANCELLED else ImportStatus.FAILED
        )
        log.completed_at = states.utc_now()
        log.error_message = error
        history.update_log(log)
