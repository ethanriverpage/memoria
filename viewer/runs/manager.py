"""Start, follow and stop runs of memoria.

Every run is a detached process that uses the normal command line, so it goes on if
the site stops. The site follows it through its events file and its processes, and
finds both again after a restart.

Runs that somebody started on the command line are only listed, once they are over.
"""

import json
import logging
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple, Union

from common.config.env import read_dotenv_file
from common.runs.options import RUN_ID_VARIABLE, new_run_id
from common.runs.registry import REPO_ROOT
from common.runs.uploads import is_processed_output, list_upload_only_albums
from viewer.db import get_db_path
from viewer.immich import saved_variables
from viewer.locks import Locked, file_lock
from viewer.processed import OutputLinker
from viewer.runs import command_line, import_step
from viewer.runs import store as states
from viewer.runs.errors import RunError
from viewer.runs.details import ExportDetails
from viewer.runs.exports import ExportError, ExportFolder
from viewer.runs.issues import Filter, IssueIndex, Source
from viewer.runs.log import find_log, read_log
from viewer.runs.messages import MessageExport, MessageFolder, count_added
from viewer.runs.overlays import OverlayMatcher
from viewer.runs.problems import (
    count_set_aside,
    list_problem_files,
    summarize_problems,
)
from viewer.runs.processes import Process, ProcessListError, find_processes
from viewer.runs.progress import EventPage, RunProgress, read_events
from viewer.runs.store import Check, Run, RunStore, format_time, now

logger = logging.getLogger(__name__)

STOP_SECONDS = 15.0
# What was added has to be completed, which takes longer if there are many messages
IMPORT_STOP_SECONDS = 600.0
_ASK_AGAIN_SECONDS = 1.0
# How long to wait for more videos with new overlays, so that they are uploaded together
MATCHED_WAIT_SECONDS = 60.0

# What to tell the user about each reason
MESSAGES = {
    "did_not_start": "memoria couldn't start. Check that its packages are installed, "
    "and restart the site.",
    "stopped_unexpectedly": "Try again, or check the free memory and disk space.",
    "site_was_stopped": "The site stopped during the run. Start it again.",
    "stopped_from_outside": "The run was stopped from outside the site.",
    "export_unavailable": "The export is no longer in the exports folder.",
    "output_not_writable": "The output folder can't be written.",
    "not_enough_space": "There isn't enough free space in the output folder.",
    "output_missing": "The output is gone. Run the export again.",
    "exports_failed": "Check that the export is complete and not damaged.",
    "input_not_found": "The export is no longer in the exports folder.",
    "input_not_a_folder": "The export is not a folder.",
    "unexpected_error": "An unexpected error stopped it. The log says where.",
    "processing_off": "Processing was turned off before it started.",
}

_ADD_AGAIN = "Add the messages again. Those that are there already aren't added twice."
IMPORT_MESSAGES = {
    "old_database": "The viewer has Instagram messages from an older version, which "
    "would be added again. Add the messages of all exports again, and choose "
    "\"Empty the viewer first\".",
    "did_not_start": "Try again, or restart the site.",
    "export_unavailable": "The export is no longer in the exports folder.",
    "import_failed": "Check that the export is complete and not damaged.",
    "site_was_stopped": f"The site stopped meanwhile. {_ADD_AGAIN}",
    "stopped_from_outside": f"It was stopped from outside the site. {_ADD_AGAIN}",
    "stopped_unexpectedly": _ADD_AGAIN,
}

CHECK_MESSAGES = {
    "did_not_start": "The check couldn't start.",
    "files_unreadable": "The site may not read some files of the output.",
    "immich_auth_failed": "Immich refused the key. Check it and its permissions.",
    "immich_not_configured": "Immich isn't set up. Connect it in Settings.",
    "immich_unavailable": "Immich didn't answer. Check that it is running.",
    "memory_unavailable": "The list of earlier uploads can't be read. Check "
    "UPLOAD_DATABASE_PATH.",
    "output_missing": "The output is gone.",
    "output_unreadable": "The output can't be read. Check that its drive is connected.",
    "site_was_stopped": "The site was not running.",
    "stopped_from_outside": "The check was stopped from outside the site.",
    "stopped_unexpectedly": "The check stopped unexpectedly.",
    "unexpected_error": "An unexpected error stopped the check. Try again.",
}

COPIES_MESSAGES = {
    **CHECK_MESSAGES,
    "copies_changed": "The number of copies has changed, so nothing was moved.",
    "did_not_start": "memoria couldn't start.",
    "stopped_from_outside": "It was stopped from outside the site.",
    "stopped_unexpectedly": "It stopped unexpectedly.",
    "trash_off": "The trash is turned off in Immich, so nothing was moved.",
    "unexpected_error": "An unexpected error stopped it. Try again.",
}

_COPIES_COUNTS = ("files", "in_immich", "extra", "moved", "left")
_CHECK_COUNTS = (
    "files",
    "found",
    "missing",
    "in_trash",
    "unsupported",
    "unreadable",
    "not_in_album",
    "album_unknown",
)

# Files were sent to Immich, so there is something to check
_UPLOADED = ("complete", "incomplete")

# Results of an upload after which there is nothing to upload again
_NOTHING_TO_UPLOAD = (
    "no_upload_targets",
    "no_processor_matched",
    "processor_not_in_export",
)


# What to look for in exports
_FILES = "files"
_MESSAGES = "messages"

# In place of the ID of a run, for output that no run of the site made
OLDER_OUTPUT = "older"


class DataFolderInUse(Exception):
    """Another site looks after the runs in this data folder."""


@dataclass(frozen=True)
class RunsOff:
    """Why something can't be used on this site."""

    code: str
    message: str


def _set_aside(run: Run) -> Optional[int]:
    return run.progress["files"].get("set_aside") if run.progress else None


def _count_accounts(run: Run, key: str) -> int:
    accounts = (run.progress or {}).get("accounts") or []
    return sum(account.get(key) or 0 for account in accounts)


def _state_of(finished: Dict[str, Any]) -> str:
    """Return the state that the last event of a run stands for."""
    return {
        "succeeded": states.SUCCEEDED,
        "interrupted": states.INTERRUPTED,
    }.get(finished.get("status", ""), states.FAILED)


class RunManager:
    """Runs exports one at a time, in the order they were asked for."""

    def __init__(
        self,
        data: Path,
        exports: Optional[Path],
        output: Optional[Path],
        env_file: Optional[Path] = None,
        poll_seconds: float = 1.0,
        stop_seconds: float = STOP_SECONDS,
        messages: Optional[MessageFolder] = None,
        processing_off: Optional[RunsOff] = None,
        detached: bool = True,
        older_output: Optional[Path] = None,
        matched_wait_seconds: float = MATCHED_WAIT_SECONDS,
        show_names: bool = False,
        linked_output: Optional[Path] = None,
    ):
        """Prepare the manager. Nothing runs before start().

        Args:
            data: Folder for runs.db and the files of each run.
            exports: Folder with the exports.
            output: Folder that gets a folder with the output of each run.
            env_file: File with more settings, such as the Immich key.
            poll_seconds: How often to check on a run.
            stop_seconds: How long a run may take to stop before it is forced to.
            messages: Folder with the exports whose messages can be added to the site.
            processing_off: Why exports can't be processed. Needed without exports or
                output. Messages can be added all the same.
            detached: Whether imports are processes that go on if the site stops. If
                not, they are threads, as Windows lacks what is needed for the first.
            older_output: Folder with output of the command line, for its overlays.
            matched_wait_seconds: How long to wait for more videos with new overlays
                before they are uploaded.
            linked_output: Another folder with output whose files the site shows instead
                of the originals (default: older_output).
            show_names: Whether names of files and logs can be asked for. Only for sites
                with a password.
        """
        assert processing_off or (exports and output)
        self.exports = ExportFolder(exports) if exports else None
        self.messages = messages
        self.processing_off = processing_off
        self._show_names = show_names
        self._detached = detached
        self._data = data
        self._folder = data / "runs"
        self._output = output.resolve() if output else None
        self._older_output = older_output.resolve() if older_output else None
        self._env_file = env_file
        self._poll_seconds = poll_seconds
        self._stop_seconds = stop_seconds

        self._overlays = OverlayMatcher()
        linked = linked_output or older_output
        self._linked_output = linked.resolve() if linked else None
        self._linker = OutputLinker()
        self._matched_wait_seconds = matched_wait_seconds
        self._matched_wait_until = 0.0
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stopping = False
        self._thread: Optional[threading.Thread] = None
        self._data_lock: Optional[AbstractContextManager] = None
        self._store: Optional[RunStore] = None
        self._issue_index: Optional[IssueIndex] = None
        self._export_details: Optional[ExportDetails] = None
        self._forget()

    def _forget(self) -> None:
        """Reset what is only known about the current run."""
        self._child: Union[subprocess.Popen, import_step.ImportThread, None] = None
        self._progress: Dict[str, RunProgress] = {}
        self._seen_alive = False
        self._stop_started: Optional[float] = None
        self._ask_again_at = 0.0
        self._signals: Set[int] = set()

    # Life of the site

    def start(self) -> None:
        """Take over the runs of the data folder and start working.

        Raises:
            DataFolderInUse: If another site already does this
        """
        self._folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        data_lock = file_lock(self._data / "runs.lock")
        try:
            data_lock.__enter__()
        except Locked:
            raise DataFolderInUse from None
        self._data_lock = data_lock
        self._store = RunStore(self._data / "runs.db")
        self._stopping = False
        self._forget()
        parts: Dict[str, Callable[[Path], Any]] = {}
        if self.exports:
            parts[_FILES] = self.exports.describe
        if self.messages:
            parts[_MESSAGES] = self.messages.describe
        self._export_details = ExportDetails(self._data / "runs.db", parts)
        self._issue_index = IssueIndex(
            self._data / "runs.db", self.exports.root if self.exports else None
        )
        self._issue_index.start()
        self._linker.start()
        self.link_outputs()
        self._read_all_issues()
        self._thread = threading.Thread(target=self._work, name="runs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop looking after the runs. The current one goes on by itself.

        Only an import that is a thread has to end, which keeps what it added.
        """
        self._stopping = True
        self._wake.set()
        if self._thread:
            self._thread.join()
            self._thread = None
        if isinstance(self._child, import_step.ImportThread):
            self._child.cancel(wait=True)
        self._linker.stop()
        if self._issue_index:
            self._issue_index.stop()
            self._issue_index = None
        if self._export_details:
            self._export_details.stop()
            self._export_details = None
        if self._store:
            self._store.close()
            self._store = None
        if self._data_lock:
            self._data_lock.__exit__(None, None, None)
            self._data_lock = None

    def link_outputs(self) -> None:
        """Find the processed files in all outputs, for the site to show them."""
        if self._linked_output:
            self._linker.add(self._linked_output)
        # Newer output goes last, as that is what is shown if there are several
        for run in self._db.with_output():
            self._link(run)

    def _link(self, run: Run) -> None:
        output = self._output_of(run)
        if run.command_output:
            output = Path(run.command_output)
        # Files can be cut off if a run was stopped
        is_complete = run.state == states.SUCCEEDED or (
            run.state == states.FAILED and run.reason == "exports_failed"
        )
        if output and is_complete and not run.upload_of:
            self._linker.add(output)

    def _read_all_issues(self) -> None:
        if self._older_output:
            self._issues.add(Source(OLDER_OUTPUT, 0, self._older_output))
        for run in self._db.with_output():
            self._read_issues(run)

    def _read_issues(self, run: Run) -> None:
        output = self._output_of(run)
        # Reports are still being written before that
        if output and run.is_over and not run.upload_of and self._has_begun(run):
            self._issues.add(
                Source(run.id, run.number, output, run.exports, self._events_file(run))
            )

    # Requests

    def immich_configured(self) -> bool:
        """Whether the URL and key of Immich are set. Doesn't check them."""
        settings = self._settings()
        return bool(
            settings.get("IMMICH_INSTANCE_URL") and settings.get("IMMICH_API_KEY")
        )

    def free_space(self) -> Optional[int]:
        """Return the free bytes in the output folder, or None if it isn't known."""
        if self._output is None:
            return None
        try:
            return shutil.disk_usage(self._output).free
        except OSError:
            return None

    def is_available(self) -> bool:
        """Whether a folder with exports is there."""
        if self.exports is None or self.exports.is_available():
            return True
        # Without the only other folder, there is just nothing in it
        return self.messages is not None and self.messages.root.is_dir()

    def list_exports(
        self, refresh: bool = False, wait: bool = True
    ) -> List[Dict[str, Any]]:
        """List the exports for the API, each of them once. See look_at_exports()."""
        return self.look_at_exports(refresh, wait)[0]

    def look_at_exports(
        self, refresh: bool = False, wait: bool = True
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """List the exports, and say whether the list may still change by itself.

        Args:
            refresh: Look into them again, also if they seem to be the same.
            wait: Look into those that are new or have changed first, which can take
                minutes. If not, is_checking is true for those that nothing is known of
                yet, and for others it is what was found before.
        """
        folder = self.exports
        names = folder.names() if folder else []
        roots = self._message_folders()
        keys = [(_FILES, folder.root / name) for name in names if folder]
        keys += [(_MESSAGES, path) for path in roots]
        # Each export is done with before the next one
        keys.sort(key=lambda key: (key[1].name, key[0]))
        details, is_looking = self._details.get(keys, refresh, wait)
        found = self._name_messages(roots, details)
        added = count_added(found) if found else {}
        runs = self.last_runs("process")
        imports = self.last_runs("messages")
        unknown = {path.name for part, path in keys if (part, path) not in details}
        items: Dict[str, Dict[str, Any]] = {}
        for name in names:
            files = (details.get((_FILES, folder.root / name)) if folder else None) or {}
            if not files and any(e.nested_in == name for e in found.values()):
                continue  # The exports in it are listed instead
            items[name] = {
                "processors": files.get("processors", []),
                "albums": files.get("albums", []),
                "can_process": not self.processing_off and files.get("has_media", False),
            }
        for name in [*found, *unknown]:
            items.setdefault(
                name, {"processors": [], "albums": [], "can_process": False}
            )
        result = []
        for name, item in sorted(items.items()):
            export = found.get(name)
            messages = export and {
                "platforms": list(export.platforms),
                "estimated": export.estimated,
                "added": added[name].count if name in added else None,
                "is_complete": name in added and added[name].is_complete,
                "last_run": imports.get(name),
            }
            result.append(
                {
                    "name": name,
                    **item,
                    "last_run": runs.get(name),
                    "messages": messages,
                    "is_checking": name in unknown,
                }
            )
        return result, is_looking

    @property
    def _details(self) -> ExportDetails:
        assert self._export_details is not None, "The manager was not started"
        return self._export_details

    def _message_folders(self) -> List[Path]:
        """List the folders that can have something for the site."""
        if self.messages is None:
            return []
        folders = self.messages.folders()
        if self.exports is None or not self._is_shared_folder():
            return folders
        # The same rules as for runs, which keep out links to other places
        names = set(self.exports.names())
        return [path for path in folders if path.name in names]

    def _name_messages(
        self, folders: List[Path], details: Dict[Tuple[str, Path], Any]
    ) -> Dict[str, MessageExport]:
        if self.messages is None:
            return {}
        return self.messages.exports(
            details.get((_MESSAGES, path)) or [] for path in folders
        )

    def _message_exports(self) -> Dict[str, MessageExport]:
        """Return the exports whose messages can be added."""
        folders = self._message_folders()
        details, _ = self._details.get((_MESSAGES, path) for path in folders)
        return self._name_messages(folders, details)

    def _find_messages(self, name: str) -> Optional[MessageExport]:
        """Return one of these exports. Waits for others only if it has to."""
        folders = self._message_folders()
        own = [path for path in folders if path.name == name.split("/")[0]]
        self._details.get((_MESSAGES, path) for path in own)
        known, _ = self._details.get([(_MESSAGES, p) for p in folders], wait=False)
        export = self._name_messages(folders, known).get(name)
        # It can be in a folder that wasn't looked into yet
        return export or self._message_exports().get(name)

    def _is_shared_folder(self) -> bool:
        """Whether messages are read from the same folder that runs use."""
        return bool(
            self.exports
            and self.messages
            and self.exports.root == self.messages.root.resolve()
        )

    def names_of(self, paths: Optional[List[str]]) -> List[str]:
        """Return the names of exports with messages. All of them without paths."""
        exports = self._message_exports()
        return [
            name
            for name, export in exports.items()
            if paths is None or str(export.path) in paths
        ]

    def create(
        self,
        names: List[str],
        upload: bool = False,
        process: bool = True,
        messages: bool = False,
        replace_messages: bool = False,
    ) -> Dict[str, Any]:
        """Add a run to the queue.

        Args:
            names: The exports.
            upload: Upload the output to Immich. Needs process.
            process: Process the photos and videos.
            messages: Add the messages to the site, before anything else.
            replace_messages: Delete the messages of all exports first.

        Raises:
            RunError: If an export can't be used, or something isn't set up
        """
        names = list(dict.fromkeys(names))
        if not names:
            raise RunError(422, "NO_EXPORTS", "Choose at least one export.")
        if not process and not messages:
            raise RunError(422, "NOTHING_TO_DO", "Choose what to do with the export.")
        if upload and not process:
            raise RunError(
                422, "NOTHING_TO_UPLOAD", "Only processed files can be uploaded."
            )
        if replace_messages and not messages:
            raise RunError(
                422, "NO_NEW_MESSAGES", "Messages are only deleted if others are added."
            )
        if process:
            self._require_processing()
        if upload:
            self._require_immich()
        for name in names:
            try:
                if process:
                    self._resolve(name)
                if messages:
                    self._resolve_messages(name)
            except ExportError as e:
                status = 404 if e.code == "EXPORT_NOT_FOUND" else 409
                raise RunError(status, e.code, str(e)) from None
        id = new_run_id()
        output = f"{datetime.now():%Y-%m-%d_%H%M%S}_{id[-6:]}" if process else ""
        with self._lock:
            run = self._db.add(
                id,
                names,
                upload,
                output,
                process=process,
                messages=messages,
                replace_messages=replace_messages,
                messages_state=states.QUEUED if messages else None,
            )
            result = self._describe(run)
        self._wake.set()
        return result

    def _resolve(self, name: str) -> Path:
        if self.exports is None:
            raise ExportError("EXPORT_NOT_FOUND", "There is no exports folder.")
        return self.exports.resolve(name)

    def _resolve_messages(self, name: str) -> Path:
        if self.messages is None:
            raise ExportError("NO_MESSAGES", "This site can't read messages.")
        export = self._find_messages(name)
        if export is None or not export.path.exists():
            if self.exports and self._is_shared_folder():
                if any(path.name == name for path in self.messages.folders()):
                    self.exports.resolve(name)  # Says so if it isn't allowed
            raise ExportError(
                "NO_MESSAGES", "There is nothing in this export that can be added."
            )
        if self.exports and self._is_shared_folder() and export.path.is_dir():
            # The same rules as for runs, which keep out links to other files
            self.exports.resolve(export.nested_in or name)
        return export.path

    def _require_processing(self) -> None:
        if self.processing_off:
            raise RunError(503, self.processing_off.code, self.processing_off.message)

    def messages_status(self) -> Dict[str, Any]:
        """Say whether messages can be added, and whether there may be new ones."""
        with self._lock:
            last = self._db.last_import()
            return {
                "enabled": self.messages is not None,
                "active": bool(self._db.importing()),
                "version": last.messages_finished_at if last else None,
            }

    def importing(self) -> Optional[Dict[str, Any]]:
        """Return the run that adds messages now or next, if there is one."""
        with self._lock:
            runs = self._db.importing()
            return self._describe(runs[0]) if runs else None

    def upload_again(self, id: str) -> Dict[str, Any]:
        """Add a run that uploads the output of an earlier one, without processing.

        Raises:
            RunError: If the run has nothing to upload again, or Immich is not configured
        """
        self._require_processing()
        self._require_immich()
        with self._lock:
            run = self._find(id)
        state = self._upload_again(run)
        if state is None:
            raise RunError(
                409,
                "NOTHING_TO_UPLOAD_AGAIN",
                "The output of this run can't be uploaded again. Run the export again "
                "if files are missing in Immich.",
            )
        if state["status"] == "output_missing":
            raise RunError(409, "OUTPUT_MISSING", MESSAGES["output_missing"])
        original = run.upload_of or run.id
        with self._lock:
            later = self._db.last_upload_of(original)
            if later and not later.is_over:
                raise RunError(
                    409, "ALREADY_UPLOADING", "This output is already being uploaded."
                )
            self._require_no_matching(run)
            new = self._db.add(new_run_id(), run.exports, True, run.output, original)
            result = self._describe(new)
        self._wake.set()
        return result

    def _upload_again(self, run: Run) -> Optional[Dict[str, Any]]:
        """Say whether the output of a run can be uploaded again.

        Returns:
            None if there is no reason to. Otherwise status is "available" with the
            albums, or "output_missing".
        """
        # An upload can only start from output that was processed completely
        is_processed = run.state == states.SUCCEEDED or (run.upload_of and run.is_over)
        if not is_processed:
            return None
        missing = self._count_missing(run)[0]
        has_failed = (
            run.upload_result in ("incomplete", "not_attempted")
            and run.upload_reason not in _NOTHING_TO_UPLOAD
        )
        if not has_failed and not missing:
            return None
        output = self._output_of(run)
        if output is None or any(output.glob("*_consolidated")):
            # Exports that were processed together: the folder doesn't say which album
            # they belong to, so --upload-only leaves it out without an error
            return None
        albums = list_upload_only_albums(output)
        return {
            "status": "available" if albums else "output_missing",
            "albums": albums,
            "missing": missing,
        }

    def _count_missing(self, run: Run) -> Tuple[int, int]:
        """Return how many files of an output are missing, as far as is known.

        Returns:
            Tuple of (missing files, files that should be in Immich). Both are 0 if no
            file is known to be missing.
        """
        with self._lock:
            original = run.upload_of or run.id
            check = self._db.last_check(original, with_counts=True)
            if check is None or check.counts is None or check.started_at is None:
                return 0, 0
            if not check.counts["missing"]:
                return 0, 0
            for other in self._db.runs_of(original):
                # They have probably arrived since then. The next check will tell
                if (
                    other.upload_result == "complete"
                    and (other.finished_at or "") > check.started_at
                ):
                    return 0, 0
            expected = check.counts["files"] - check.counts["unsupported"]
            return check.counts["missing"], expected

    def start_check(self, id: str) -> Dict[str, Any]:
        """Check whether the output of a run is in Immich. Returns the run.

        Raises:
            RunError: If there is nothing to check, or Immich is not configured
        """
        self._require_processing()
        self._require_immich()
        with self._lock:
            run = self._find(id)
            if run.from_command_line:
                raise RunError(
                    409,
                    "COMMAND_LINE_RUN",
                    "This run was started on the command line. Check its output there, "
                    "with --check-uploaded.",
                )
            can_check = self._can_check(run)
            if can_check is None:
                raise RunError(
                    409, "NOTHING_TO_CHECK", "This run has not uploaded anything."
                )
            if can_check == "output_missing":
                raise RunError(409, "OUTPUT_MISSING", CHECK_MESSAGES["output_missing"])
            original = run.upload_of or run.id
            if any(not r.is_over for r in self._db.runs_of(original)):
                raise RunError(
                    409,
                    "ALREADY_UPLOADING",
                    "This output is being uploaded. It will be checked after that.",
                )
            self._require_no_matching(run)
            self._require_no_check(original)
            self._add_check(original)
        self._wake.set()
        return self.get(id)

    def clean_up_copies(self, id: str, expected: Optional[int] = None) -> Dict[str, Any]:
        """Look for extra copies of the output of a run in Immich, or move them.

        Args:
            id: The run.
            expected: Move this number of copies to the trash of Immich. It has to be
                what the last search found. Nothing is moved if there is another number
                by the time it starts. None only looks for them.

        Returns:
            The run.

        Raises:
            RunError: If there is nothing to look for, or the number is another one
        """
        self._require_processing()
        self._require_immich()
        with self._lock:
            run = self._find(id)
            if run.from_command_line:
                raise RunError(
                    409,
                    "COMMAND_LINE_RUN",
                    "This run was started on the command line. Look for copies there, "
                    "with --find-copies.",
                )
            can_check = self._can_check(run)
            if can_check is None:
                raise RunError(
                    409, "NOTHING_TO_CHECK", "This run has not uploaded anything."
                )
            if can_check == "output_missing":
                raise RunError(409, "OUTPUT_MISSING", COPIES_MESSAGES["output_missing"])
            original = run.upload_of or run.id
            if any(not r.is_over for r in self._db.runs_of(original)):
                raise RunError(
                    409,
                    "ALREADY_UPLOADING",
                    "This output is being uploaded. Try again after that.",
                )
            self._require_no_matching(run)
            self._require_no_check(original)
            if expected is not None:
                last = self._db.last_check(original, kind=states.COPIES)
                if not expected or expected != self._count_movable(last):
                    raise RunError(
                        409, "COPIES_CHANGED", "Look for copies again before moving them."
                    )
            self._add_check(original, states.COPIES, expected)
        self._wake.set()
        return self.get(id)

    @staticmethod
    def _count_movable(check: Optional[Check]) -> int:
        """Return how many copies can be moved, by the last search of an output."""
        if check is None or check.state != states.FINISHED or not check.counts:
            return 0
        # Only a new search can tell what is left after some were moved
        if check.expected is not None and check.reason != "copies_changed":
            return 0
        return check.counts["extra"]

    def _require_no_check(self, original: str) -> None:
        active = [c for c in self._db.active_checks() if c.run_id == original]
        if any(c.kind == states.COPIES for c in active):
            raise RunError(
                409,
                "ALREADY_CLEANING_UP",
                "The copies of this output are already being looked for or moved.",
            )
        if active:
            raise RunError(
                409, "ALREADY_CHECKING", "This output is already being checked."
            )

    def cancel_check(self, id: str, kind: str = states.ARCHIVE) -> Dict[str, Any]:
        """Cancel the check of the output of a run. Returns the run.

        Args:
            id: The run.
            kind: Which one, as an output can have checks of several kinds.

        Raises:
            RunError: If there is no check that could be cancelled
        """
        with self._lock:
            run = self._find(id)
            check = self._db.last_check(run.upload_of or run.id, kind=kind)
            if (
                check is None
                or check.is_over
                or (
                    check.state == states.RUNNING
                    and not check.cancel_requested_at
                    and self._follow(check).finished
                )
            ):
                raise RunError(409, "CHECK_IS_OVER", "It is already over.")
            if not check.cancel_requested_at:
                self._db.update_check(check.id, cancel_requested_at=now())
            if check.state == states.QUEUED:
                self._finish_check(check, states.CANCELLED)
        self._wake.set()
        return self.get(id)

    def _add_check(
        self,
        original: str,
        kind: str = states.ARCHIVE,
        expected: Optional[int] = None,
    ) -> None:
        """Queue a check, unless there is one of this kind already."""
        last = self._db.last_check(original, kind=kind)
        if last is None or last.is_over:
            id = f"check_{new_run_id()[-12:]}"
            self._db.add_check(id, original, kind, expected)

    def _can_check(self, run: Run) -> Optional[str]:
        """Return "available" or "output_missing", or None if nothing was uploaded."""
        if run.from_command_line:
            return None  # Its output can have the files of other runs
        runs = self._db.runs_of(run.upload_of or run.id)
        if not run.is_over or not any(r.upload_result in _UPLOADED for r in runs):
            return None
        return "available" if self._has_output(run) else "output_missing"

    def _has_output(self, run: Run) -> bool:
        output = self._output_of(run)
        if output is None:
            return False
        try:
            return output.is_dir() and is_processed_output(output)
        except OSError:
            return True  # It is there. The check says that it can't be read

    def _output_of(self, run: Run) -> Optional[Path]:
        """Return the folder with the output of a run, or None if it has none.

        Runs of the command line have none here, as others can share it.
        """
        if run.upload_of and not run.output:
            return self._matched_folder(run.upload_of)
        if self._output is None or not run.output:
            return None
        return self._output / run.output

    def _require_immich(self) -> None:
        if not self.immich_configured():
            raise RunError(
                409,
                "IMMICH_NOT_CONFIGURED",
                "Immich isn't set up. Connect it in Settings, or process without "
                "uploading.",
            )

    def recent(self, limit: int, before: Optional[str] = None) -> List[Dict[str, Any]]:
        """List runs, newest first. before is the ID of the last run of a page."""
        with self._lock:
            number = self._find(before).number if before else None
            return [self._describe(run) for run in self._db.recent(limit, number)]

    def get(self, id: str) -> Dict[str, Any]:
        """Return a run with its progress, and what became of its upload."""
        with self._lock:
            run = self._find(id)
            progress = run.progress or self._follow(run).to_dict()
            result = {**self._describe(run), "progress": progress}
            original = run.upload_of or run.id
            check = self._db.last_check(original)
            result["check"] = self._describe_check(check) if check else None
            # Still worth knowing if the newest one was stopped or is under way
            known = self._db.last_check(original, with_counts=True)
            result["earlier_check"] = (
                self._describe_check(known) if known and known != check else None
            )
            copies = self._db.last_check(original, kind=states.COPIES)
            result["copies"] = self._describe_copies(copies) if copies else None
            result["can_check"] = self._can_check(run)
            later = self._db.last_upload_of(original)
            if later and later.number > run.number:
                result["later_upload"] = self._describe(later)
            else:
                result["later_upload"] = None
        result["upload_again"] = self._upload_again(run)
        result["shows_files"] = self._show_names
        result["has_log"] = self._show_names and self._find_log(run) is not None
        return result

    def cancel(self, id: str) -> Dict[str, Any]:
        """Cancel a run. One that has started needs a moment to stop.

        Raises:
            RunError: If the run is already over
        """
        with self._lock:
            run = self._find(id)
            if run.is_over or (
                run.state == states.RUNNING
                and not run.cancel_requested_at
                and self._follow(run).finished
            ):
                raise RunError(409, "RUN_IS_OVER", "This run is already over.")
            if not run.cancel_requested_at:
                self._db.update(id, cancel_requested_at=now())
            if run.state == states.QUEUED:
                self._finish(self._find(id), states.CANCELLED)
            result = self._describe(self._find(id))
        self._wake.set()
        return result

    def events(self, id: str, since: int, limit: int) -> EventPage:
        """Return the events of a run after a position."""
        with self._lock:
            run = self._find(id)
            end = run.events_end
            if end is None:
                progress = self._follow(run)
                end = progress.position if progress.finished else None
        page = read_events(self._events_file(run), run.id, since, end, limit)
        # Nothing follows once the run is over and everything up to there is read
        done = page.finished or (run.is_over and page.next >= (end or 0))
        return page._replace(finished=done)

    def problems(self, id: str) -> List[Dict[str, Any]]:
        """Return the problems of a run, grouped by reason."""
        with self._lock:
            run = self._find(id)
        output = self._output_of(run)
        return summarize_problems(output) if output else []

    def problem_files(self, id: str, reason: str) -> Tuple[List[str], int]:
        """Return the names of the files with a problem, and how many have no name.

        Raises:
            RunError: If the site has no password. This goes for all names.
        """
        self._require_names()
        with self._lock:
            run = self._find(id)
        output = self._output_of(run)
        return list_problem_files(output, reason) if output else ([], 0)

    @property
    def _issues(self) -> IssueIndex:
        if self._issue_index is None:
            raise RunError(503, "RUNS_OFF", "The site is stopping.")
        return self._issue_index

    def issues(self, wanted: Filter) -> Dict[str, Any]:
        """Count what all runs couldn't process, by kind and reason."""
        return {**self._issues.summarize(wanted), "shows_files": self._show_names}

    def unclear_overlays(self) -> List[Dict[str, Any]]:
        """Count the Snapchat messages whose overlay the user has to choose.

        Returns:
            Dicts with the ID of the run, or OLDER_OUTPUT, and the number of messages.
        """
        with self._lock:
            runs = self._db.with_output()
        found = []
        newest: Set[str] = set()
        for run in reversed(runs):
            # A later run has the same messages again
            if not run.is_over or newest.issuperset(run.exports):
                continue
            newest.update(run.exports)
            output = self._output_of(run)
            count = len(self._overlays.list(output)) if output else 0
            if count:
                found.append({"run": run.id, "exports": run.exports, "count": count})
        older = len(self.overlay_cases(OLDER_OUTPUT))
        if older:
            found.append({"run": OLDER_OUTPUT, "exports": [], "count": older})
        return found

    def issue_files(self, wanted: Filter, limit: int, offset: int) -> Dict[str, Any]:
        """Return a page of the files that runs couldn't process."""
        self._require_names()
        return self._issues.list(wanted, limit, offset)

    def issue_file(self, id: str) -> Tuple[Path, str]:
        """Return the path and name of the file of an issue."""
        self._require_names()
        return self._issues.file(id)

    def review_issues(
        self, wanted: Filter, ids: Optional[List[str]], reviewed: bool
    ) -> List[str]:
        """Mark issues as reviewed, or undo that. Returns the IDs that changed."""
        self._require_names()
        return self._issues.review(wanted, ids, reviewed)

    def check_files(self, id: str, kind: str) -> List[str]:
        """Return the files that the last check with a result didn't find.

        Args:
            id: The run.
            kind: missing, unreadable or not_in_album.
        """
        self._require_names()
        with self._lock:
            run = self._find(id)
            check = self._db.last_check(run.upload_of or run.id, with_counts=True)
            return self._db.check_files(check.id).get(kind, []) if check else []

    def log(self, id: str) -> Iterator[str]:
        """Return the lines of the log of a run, without paths, keys and messages."""
        self._require_names()
        with self._lock:
            run = self._find(id)
        path = self._find_log(run)
        if path is None:
            raise RunError(404, "NO_LOG", "This run has no log.")
        return read_log(path, self._log_replacements())

    def _find_log(self, run: Run) -> Optional[Path]:
        return find_log(self._folder / run.id, run.id)

    def _log_replacements(self) -> Dict[str, str]:
        folders = {
            Path.home(): "~",
            self._data: "[data]",
            self._output: "[output]",
            self.exports and self.exports.root: "[exports]",
        }
        shown = {str(folder): name for folder, name in folders.items() if folder}
        # It is never logged, but what other programs say could have it
        shown[self._settings().get("IMMICH_API_KEY") or ""] = "[key]"
        return shown

    def _require_names(self) -> None:
        if not self._show_names:
            raise RunError(
                403,
                "LOGIN_OFF",
                "Names of files and logs are only shown if the site has a password.",
            )

    def overlay_cases(self, id: str) -> List[Dict[str, Any]]:
        """Return the videos in the output of a run whose overlay isn't clear.

        Like the methods after it, it takes OLDER_OUTPUT as well.
        """
        if id == OLDER_OUTPUT:
            older = self._older_output
            return self._overlays.list(older) if older else []
        with self._lock:
            run = self._find(id)
        output = self._output_of(run)
        # The files are still being written before that
        if output is None or not run.is_over:
            return []
        return self._overlays.list(output)

    def overlay_video(self, id: str, case: str, number: int) -> Path:
        """Return the path of a video from overlay_cases()."""
        return self._overlays.video(self._require_output(id), case, number)

    def overlay_picture(
        self, id: str, case: str, number: int, cropped: bool = False
    ) -> bytes:
        """Return an overlay from overlay_cases() as a PNG."""
        return self._overlays.overlay(self._require_output(id), case, number, cropped)

    def match_overlays(
        self, id: str, case: str, chosen: List[Optional[int]]
    ) -> Optional[str]:
        """Add the chosen overlays to the videos of a case.

        The new videos are uploaded if the output was uploaded as well. Nobody knows
        that about OLDER_OUTPUT, so its new videos always are.

        Returns:
            The ID of the run that uploads them, if there is one

        Raises:
            RunError: If that isn't possible, or the output is in use
        """
        output = self._require_output(id)
        with self._lock:
            if id != OLDER_OUTPUT:
                self._require_unused_output(self._find(id))
            self._overlays.begin(output, case)
        made = self._overlays.save(output, case, chosen)
        if made:
            self._linker.add(output)
        if not made or not self._uploads_matched(id):
            return None
        try:
            return self._upload_matched(made)
        except OSError:
            logger.exception("Can't upload videos with new overlays")
            return None

    def _uploads_matched(self, id: str) -> bool:
        if self.processing_off or not self.immich_configured():
            return False
        if id == OLDER_OUTPUT:
            return True
        with self._lock:
            run = self._find(id)
            runs = self._db.runs_of(run.upload_of or run.id)
        return any(r.upload_result in _UPLOADED for r in runs)

    def _upload_matched(self, videos: List[Path]) -> Optional[str]:
        """Add a run that uploads only these videos, or add them to one that waits."""
        # The folders say which album they belong to: Snapchat/{username}/messages
        videos = [
            path
            for path in dict.fromkeys(videos)
            if (path.parts[-4], path.parts[-2]) == ("Snapchat", "messages")
        ]
        if not videos:
            return None
        with self._lock:
            waiting = [
                r for r in self._db.active() if r.is_matched and r.state == states.QUEUED
            ]
            id = waiting[0].id if waiting else new_run_id()
            for path in videos:
                album = self._matched_folder(id).joinpath(*path.parts[-4:-1])
                # Several outputs can have files with the same name
                folder, number = album, 1
                while (folder / path.name).is_symlink():
                    number += 1
                    folder = album / str(number)
                folder.mkdir(parents=True, exist_ok=True)
                (folder / path.name).symlink_to(path)
            if not waiting:
                self._db.add(id, [], True, "", upload_of=id)
            self._matched_wait_until = time.monotonic() + self._matched_wait_seconds
        self._wake.set()
        return id

    def _matched_folder(self, id: str) -> Path:
        """Return the folder with links to the videos that a run uploads."""
        return self._folder / id / "matched"

    def _is_waiting_for_more(self, run: Run) -> bool:
        return (
            run.is_matched
            and run.state == states.QUEUED
            and (
                time.monotonic() < self._matched_wait_until or self._overlays.is_busy()
            )
        )

    def _require_unused_output(self, run: Run) -> None:
        original = run.upload_of or run.id
        if any(not r.is_over for r in [run, *self._db.runs_of(original)]) or any(
            check.run_id == original for check in self._db.active_checks()
        ):
            raise RunError(
                409,
                "OUTPUT_IN_USE",
                "This output is being uploaded or checked. Try again after that.",
            )

    def _require_output(self, id: str) -> Path:
        if id == OLDER_OUTPUT:
            output = self._older_output
        else:
            with self._lock:
                output = self._output_of(self._find(id))
        if output is None or not output.is_dir():
            raise RunError(409, "OUTPUT_MISSING", MESSAGES["output_missing"])
        return output

    def _require_no_matching(self, run: Run) -> None:
        output = self._output_of(run)
        if output and self._overlays.is_busy(output):
            raise RunError(
                409, "OUTPUT_IN_USE", "Overlays are being added. Try again after that."
            )

    def last_runs(self, part: str = "process") -> Dict[str, Dict[str, Any]]:
        """Return the newest run of each export that has a part."""
        with self._lock:
            return {
                export: self._describe(run)
                for export, run in self._db.last_by_export(part).items()
            }

    @property
    def _db(self) -> RunStore:
        if self._store is None:
            raise RunError(503, "RUNS_OFF", "The site is stopping.")
        return self._store

    def _find(self, id: str) -> Run:
        run = self._db.get(id)
        if run is None:
            raise RunError(404, "RUN_NOT_FOUND", "There is no such run.")
        return run

    def _describe(self, run: Run) -> Dict[str, Any]:
        """Return a run for the API."""
        ahead = None
        if run.state == states.QUEUED:
            ahead = sum(
                1
                for other in self._db.active()
                if other.state == states.RUNNING or other.number < run.number
            )
        missing, expected = self._count_missing(run)
        checks = {
            check.kind
            for check in self._db.active_checks()
            if check.run_id == (run.upload_of or run.id)
        }
        return {
            "id": run.id,
            "state": run.state,
            "exports": run.exports,
            "upload": run.upload,
            "upload_of": run.upload_of,
            "upload_result": run.upload_result,
            "upload_reason": run.upload_reason,
            "files_set_aside": _set_aside(run) or 0,
            "files_unaccounted": _count_accounts(run, "unaccounted"),
            "folders_unreadable": _count_accounts(run, "unreadable_folders"),
            "files_missing": missing,
            "files_expected": expected,
            "is_checking": states.ARCHIVE in checks,
            "is_cleaning_up": states.COPIES in checks,
            "reason": run.reason,
            "message": (MESSAGES if run.process else IMPORT_MESSAGES).get(
                run.reason or ""
            ),
            "runs_ahead": ahead,
            # Checks are short, so they go first
            "waits_for_check": run.state == states.QUEUED
            and bool(self._db.active_checks()),
            "cancelling": bool(run.cancel_requested_at) and not run.is_over,
            "created_at": run.created_at,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
            "process": run.process,
            "messages": self._describe_import(run),
            "from_command_line": run.from_command_line,
            "output": self._name_output(run) if self._has_begun(run) else None,
            "output_is_partial": self._has_begun(run)
            and run.is_over
            and not run.upload_of
            and run.state != states.SUCCEEDED,
        }

    def _name_output(self, run: Run) -> Optional[str]:
        if not run.command_output:
            return None if run.from_command_line else run.output
        # It can be anywhere, so only the whole path says where
        path = run.command_output
        return path if self._show_names else os.path.basename(path)

    @staticmethod
    def _has_begun(run: Run) -> bool:
        """Whether a run started to process its exports."""
        # Runs without messages have nothing else to start with
        return run.process and bool(
            run.process_started_at or (run.started_at and not run.messages)
        )

    def _describe_import(self, run: Run) -> Optional[Dict[str, Any]]:
        """Return what became of the messages of a run, or None if it leaves them out."""
        if not run.messages:
            return None
        result = run.messages_result or {}
        error = result.get("error")
        if run.messages_reason == "old_database":
            error = None  # The message says it all
        if error and self.messages:  # Errors about files have their whole path
            error = error.replace(f"{self.messages.root}{os.sep}", "")
        current = None
        if run.messages_state == states.RUNNING:
            status = import_step.read_status(self._folder / run.id)
            keys = ("phase", "platform", "done", "total", "added")
            current = {key: status.get(key) for key in keys}
        return {
            "state": run.messages_state,
            "reason": run.messages_reason,
            "message": IMPORT_MESSAGES.get(run.messages_reason or ""),
            "error": error,
            "replaces": run.replace_messages,
            "current": current,
            "started_at": run.messages_started_at,
            "finished_at": run.messages_finished_at,
            **{
                key: result.get(key) or 0
                for key in (
                    "added",
                    "skipped",
                    "failed",
                    "contacts_added",
                    "contacts_updated",
                )
            },
        }

    def _describe_check(self, check: Check) -> Dict[str, Any]:
        """Return a check for the API."""
        return {
            **self._describe_any_check(check),
            "status": check.status,
            "message": CHECK_MESSAGES.get(check.reason or ""),
            "has_files": self._show_names and self._db.has_check_files(check.id),
        }

    def _describe_copies(self, check: Check) -> Dict[str, Any]:
        """Return a search for copies for the API."""
        return {
            **self._describe_any_check(check),
            "message": COPIES_MESSAGES.get(check.reason or ""),
            "expected": check.expected,
            "movable": self._count_movable(check),
        }

    def _describe_any_check(self, check: Check) -> Dict[str, Any]:
        is_running = check.state == states.RUNNING
        return {
            "id": check.id,
            "state": check.state,
            "reason": check.reason,
            "counts": check.counts,
            "current": self._follow(check).current if is_running else None,
            "waits_for_run": check.state == states.QUEUED
            and any(r.state == states.RUNNING for r in self._db.active()),
            "cancelling": bool(check.cancel_requested_at) and not check.is_over,
            "created_at": check.created_at,
            "started_at": check.started_at,
            "finished_at": check.finished_at,
        }

    # Work in the background

    def _work(self) -> None:
        while not self._stopping:
            self._wake.clear()
            try:
                self.check()
            except ProcessListError:
                logger.warning("Can't list processes, so the run can't be checked")
            except Exception:
                logger.exception("Looking after the runs failed")
            self._wake.wait(self._poll_seconds)

    def check(self) -> None:
        """Look at the current run or check, and start the next one if there is none."""
        with self._lock:
            current = self._current()
            if current and not self._is_between_parts(current):
                self._look_after(current)
            self._delete_temporary_files()
            try:
                self._take_over_recorded()
            except Exception:  # The queue has to go on
                logger.exception("Can't list the runs of the command line")
        while not self._stopping:
            with self._lock:
                run = self._current()
                if run and not self._is_between_parts(run):
                    return
                check = next(iter(self._db.active_checks()), None)
                if check and not run:
                    if self._launch_check(check):
                        return
                    continue
                waiting = self._db.active()
                run = run or next(
                    (r for r in waiting if not self._is_waiting_for_more(r)), None
                )
            if run is None:
                return
            assert isinstance(run, Run)
            if run.messages_state == states.QUEUED:
                paths, problem = self._look_at_messages(run)
            else:
                # Large exports take a while to look through: requests don't wait for it
                paths, problem = self._look_at_exports(run)
            with self._lock:
                run = self._find(run.id)
                if run.is_over:  # Cancelled meanwhile
                    continue
                if run.cancel_requested_at:
                    self._finish(run, states.CANCELLED)
                    continue
                if run.state == states.QUEUED and self._db.active_checks():
                    continue  # Asked for meanwhile
                if run.messages_state == states.QUEUED:
                    if problem:
                        self._finish_import(run, states.FAILED, problem)
                    elif self._launch_import(run, paths):
                        return
                elif problem:
                    self._finish(run, states.FAILED, problem)
                elif self._launch(run, paths):
                    return

    @staticmethod
    def _is_between_parts(item: Union[Run, Check]) -> bool:
        """Whether the import of a run is over, and processing has not started."""
        return (
            isinstance(item, Run)
            and item.state == states.RUNNING
            and item.messages
            and not item.is_importing
            and not item.process_started_at
        )

    def _current(self) -> Union[Run, Check, None]:
        """Return the run or check that is running. There is only one at a time."""
        active = [*self._db.active_checks(), *self._db.active()]
        return next((i for i in active if i.state == states.RUNNING), None)

    def _look_at_messages(self, run: Run) -> Tuple[List[Path], Optional[str]]:
        """Return the exports to import, or the reason why they can't be used."""
        try:
            return [self._resolve_messages(name) for name in run.exports], None
        except ExportError:
            return [], "export_unavailable"

    def _look_at_exports(self, run: Run) -> Tuple[List[Path], Optional[str]]:
        """Return the folders of the exports, or the reason why they can't be used."""
        output = self._output_of(run)
        if self.processing_off or self.exports is None or output is None:
            return [], "processing_off"
        if run.upload_of:
            # Neither the exports nor more space are needed
            if list_upload_only_albums(output):
                return [], None
            return [], "output_missing"
        try:
            paths = [self.exports.resolve(name) for name in run.exports]
        except ExportError:
            return [], "export_unavailable"
        free = self.free_space()
        # The output has a copy of every file, and zips are unpacked first
        if free is not None and free < sum(
            self.exports.size(p) + self.exports.unpacked_size(p) for p in paths
        ):
            return [], "not_enough_space"
        return paths, None

    def _launch(self, run: Run, paths: List[Path]) -> bool:
        """Start to process the exports of a run. Returns whether it is running now."""
        folder = self._folder / run.id
        output = self._output_of(run)
        assert output is not None
        if not run.upload_of:
            try:
                output.mkdir()
            except OSError:
                self._finish(run, states.FAILED, "output_not_writable")
                return False
        try:
            folder.mkdir(mode=0o700, exist_ok=run.messages or run.is_matched)
            if run.upload_of:
                source = ["--upload-only", str(output)]
            elif len(paths) == 1:
                source = [str(paths[0])]
            else:
                # The command line takes one export or a folder of exports
                chosen = folder / "exports"
                chosen.mkdir()
                for path in paths:
                    (chosen / path.name).symlink_to(path, target_is_directory=True)
                source = ["--originals", str(chosen)]

            self._start_process(run, self._command(run, source, output))
        except OSError:
            logger.exception("Can't start a run")
            self._finish(self._find(run.id), states.FAILED, "did_not_start")
            return False
        return True

    def _launch_import(self, run: Run, paths: List[Path]) -> bool:
        """Start to add the messages of a run. Returns whether it is running now."""
        assert self.messages is not None
        folder = self._folder / run.id
        chosen = [str(path) for path in paths]
        root = self.messages.root
        try:
            folder.mkdir(mode=0o700)
            if self._detached:
                self._start_process(run, self._import_command(root, chosen, run))
            else:
                self._mark_started(run)
                self._child = import_step.ImportThread(
                    run.id, folder, root, chosen, run.replace_messages
                )
                self._seen_alive = True
        except OSError:
            logger.exception("Can't start an import")
            self._finish_import(self._find(run.id), states.FAILED, "did_not_start")
            return False
        return True

    @staticmethod
    def _import_command(root: Path, paths: List[str], run: Run) -> List[str]:
        command = [sys.executable, str(REPO_ROOT / "memoria.py"), "import-messages"]
        command += ["--database", str(get_db_path().absolute()), "--root", str(root)]
        if run.replace_messages:
            command.append("--replace")
        return [*command, "--", *paths]

    def _launch_check(self, check: Check) -> bool:
        """Start a queued check. Returns whether it is running now."""
        run = self._find(check.run_id)
        output = self._output_of(run)
        if output is None or not self._has_output(run):
            self._finish_check(check, states.FAILED, "output_missing")
            return False
        try:
            (self._folder / check.id).mkdir(mode=0o700)
            if check.kind == states.COPIES:
                source = ["--find-copies", str(output)]
                if check.expected is not None:
                    source += ["--move-to-trash", str(check.expected)]
            else:
                source = ["--check-uploaded", str(output)]
            self._start_process(check, self._command(check, source))
        except OSError:
            logger.exception("Can't start a check")
            self._finish_check(check, states.FAILED, "did_not_start")
            return False
        return True

    def _start_process(self, item: Union[Run, Check], command: List[str]) -> None:
        self._mark_started(item)
        self._child = subprocess.Popen(
            command,
            cwd=self._folder / item.id,
            env=self._environment(item),
            stdin=subprocess.DEVNULL,
            # The Immich command writes here too, and could show the key
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._seen_alive = True
        self._save(item, pid=self._child.pid)

    def _mark_started(self, item: Union[Run, Check]) -> None:
        """Store that something starts, first, so that nothing is ever started twice."""
        self._forget()
        time = now()
        values = {"state": states.RUNNING, "started_at": item.started_at or time}
        if isinstance(item, Run):
            values["pid"] = None  # Of the import
            if item.messages_state == states.QUEUED:
                values |= {
                    "messages_state": states.RUNNING,
                    "messages_started_at": time,
                }
            else:
                values["process_started_at"] = time
        self._save(item, **values)

    def _save(self, item: Union[Run, Check], **values: Any) -> None:
        if isinstance(item, Check):
            self._db.update_check(item.id, **values)
        else:
            self._db.update(item.id, **values)

    def _command(
        self,
        item: Union[Run, Check],
        source: List[str],
        output: Optional[Path] = None,
    ) -> List[str]:
        command = [sys.executable, str(REPO_ROOT / "memoria.py"), *source]
        command += ["--events-file", str(self._events_file(item))]
        if self._env_file:
            command += ["--env-file", str(self._env_file)]
        if isinstance(item, Check):
            if item.kind == states.COPIES:
                return command
            return [*command, "--check-names", str(self._check_names_file(item))]
        if not item.upload_of:
            command += ["-o", str(output)]
        command.append("-v")
        command.append("--skip-uploaded" if item.upload else "--skip-upload")
        return command

    def _environment(self, run: Union[Run, Check]) -> Dict[str, str]:
        environment = {**os.environ, RUN_ID_VARIABLE: run.id}
        # --upload-only can't read the folders that parallel runs make
        environment["MEMORIA_PARALLEL"] = "false"
        # The run has its own working folder, so relative paths would change
        settings = self._settings()
        # The run reads the environment and .env itself, but not what the page saved
        environment |= saved_variables(self._data, self._outside_settings())
        temporary = settings.get("PREPROCESSING_DIR")
        environment["PREPROCESSING_DIR"] = (
            os.path.abspath(temporary)
            if temporary
            else str(self._folder / run.id / "temporary")
        )
        for name in ("DEDUP_DATABASE_PATH", "UPLOAD_DATABASE_PATH"):
            if settings.get(name):
                environment[name] = os.path.abspath(os.path.expanduser(settings[name]))
        return environment

    def _settings(self) -> Dict[str, str]:
        """Return the settings that a run gets. They hold the key: keep them inside."""
        outside = self._outside_settings()
        return {**outside, **saved_variables(self._data, outside)}

    def _outside_settings(self) -> Dict[str, str]:
        """Return the settings from the environment and .env, which always win."""
        from_file = read_dotenv_file(self._env_file) if self._env_file else {}
        return {**from_file, **os.environ}

    def _check_names_file(self, check: Check) -> Path:
        return self._folder / check.id / "names.json"

    def _events_file(self, run: Union[Run, Check]) -> Path:
        return self._folder / run.id / "events.jsonl"

    def _follow(self, run: Union[Run, Check]) -> RunProgress:
        """Return the progress of a run up to now."""
        progress = self._progress.setdefault(run.id, RunProgress())
        if run.started_at:
            progress.follow(self._events_file(run), run.id)
        if run.state != states.RUNNING:
            del self._progress[run.id]
        return progress

    def _look_after(self, run: Union[Run, Check]) -> None:
        """See how the current run or check is doing."""
        self._follow(run)
        if self._child is not None and self._child.poll() is None:
            if run.cancel_requested_at and isinstance(
                self._child, import_step.ImportThread
            ):
                self._child.cancel()
            elif run.cancel_requested_at:
                self._stop_group(run, signal.SIGINT)
            return

        members = self._members(run)
        if any(p.pid == p.group for p in members):
            self._seen_alive = True
            if run.cancel_requested_at:
                self._stop_group(run, signal.SIGINT)
            return
        if members:
            # Workers go on for a long time without the main process, but their work
            # leads nowhere. The run is over once they are gone.
            self._stop_group(run, signal.SIGTERM)
            return

        # Everything is written now
        if isinstance(run, Check):
            self._conclude_check(run)
        elif run.is_importing:
            self._conclude_import(run)
        else:
            self._conclude(run)

    def _conclude_import(self, run: Run) -> None:
        """Judge an import whose process is gone."""
        status = import_step.read_status(self._folder / run.id)
        state, reason = status.get("state"), status.get("reason")
        if state == states.CANCELLED and not run.cancel_requested_at:
            # Threads end with the site
            reason = "stopped_from_outside" if self._detached else "site_was_stopped"
            state = states.INTERRUPTED
        elif state in (None, states.RUNNING):
            if run.cancel_requested_at:
                state = states.CANCELLED
            elif not self._seen_alive:
                state, reason = states.INTERRUPTED, "site_was_stopped"
            elif state is None:
                state, reason = states.FAILED, "did_not_start"
            else:
                state, reason = states.FAILED, "stopped_unexpectedly"
            try:
                import_step.close_log(run.id, state, IMPORT_MESSAGES.get(reason or ""))
            except sqlite3.Error:
                logger.exception("Can't complete the history of imports")
        self._finish_import(run, state, reason, status.get("result"))

    def _finish_import(
        self,
        run: Run,
        state: str,
        reason: Optional[str] = None,
        result: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Store how an import ended. Whatever that was, the other parts follow."""
        self._db.update(
            run.id,
            messages_state=state,
            messages_reason=reason,
            messages_finished_at=now(),
            messages_result=result,
        )
        if run.state == states.RUNNING:
            self._forget()
        run = self._find(run.id)
        if not run.process:
            self._finish(run, state, reason)
        elif run.cancel_requested_at:
            self._finish(run, states.CANCELLED)

    def _conclude(self, run: Run) -> None:
        """Judge a run whose processes are gone."""
        progress = self._follow(run)
        finished = progress.finished
        if run.cancel_requested_at:
            self._finish(run, states.CANCELLED)
        elif finished:
            state = _state_of(finished)
            reason = finished.get("reason")
            if state == states.INTERRUPTED:
                reason = "stopped_from_outside"
            elif state == states.FAILED:
                if run.upload_of:
                    # Only uploads can fail here, and they have their own result
                    reason = reason or "upload_failed"
                    if reason == "input_not_found":
                        reason = "output_missing"
                reason = reason or "exports_failed"
            self._finish(run, state, reason)
        elif not self._seen_alive:
            self._finish(run, states.INTERRUPTED, "site_was_stopped")
        elif not progress.started:
            self._finish(run, states.FAILED, "did_not_start")
        else:
            self._finish(run, states.FAILED, "stopped_unexpectedly")

    def _conclude_check(self, check: Check) -> None:
        """Judge a check whose processes are gone."""
        progress = self._follow(check)
        finished = progress.finished
        if check.cancel_requested_at:
            self._finish_check(check, states.CANCELLED)
        elif not finished:
            if not self._seen_alive:
                self._finish_check(check, states.INTERRUPTED, "site_was_stopped")
            elif not progress.started:
                self._finish_check(check, states.FAILED, "did_not_start")
            else:
                self._finish_check(check, states.INTERRUPTED, "stopped_unexpectedly")
        elif finished.get("status") == "interrupted":
            self._finish_check(check, states.INTERRUPTED, "stopped_from_outside")
        elif check.kind == states.COPIES and progress.copies:
            self._finish_check(
                check, states.FINISHED, finished.get("reason"), progress.copies
            )
        elif progress.checked:
            self._finish_check(
                check, states.FINISHED, progress.checked.get("reason"), progress.checked
            )
        else:
            reason = finished.get("reason") or "unexpected_error"
            if reason == "input_not_found":
                reason = "output_missing"
            self._finish_check(check, states.FAILED, reason)

    def _finish_check(
        self,
        check: Check,
        state: str,
        reason: Optional[str] = None,
        event: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Store how a check ended. The run stays as it is."""
        event = event or {}
        is_archive = check.kind == states.ARCHIVE
        keys = _CHECK_COUNTS if is_archive else _COPIES_COUNTS
        counts = {key: event[key] for key in keys if key in event}
        self._db.update_check(
            check.id,
            state=state,
            reason=reason,
            finished_at=now(),
            status=event.get("status"),
            counts=counts or None,
        )
        if counts and is_archive:
            self._keep_check_files(check, event["output"])
        if check.state == states.RUNNING:
            self._forget()
        # The log can have names of files, and nothing in there is needed again
        shutil.rmtree(self._folder / check.id, ignore_errors=True)

    def _keep_check_files(self, check: Check, output: str) -> None:
        """Store the names from a check, as its folder is deleted."""
        try:
            names = json.loads(self._check_names_file(check).read_text())[output]
        except (OSError, ValueError, KeyError):
            logger.warning("The names from a check can't be read")
            return
        self._db.set_check_files(check, names)

    def _members(self, run: Union[Run, Check]) -> List[Process]:
        """List the live processes of a run, and only those."""
        if not self._detached:
            return []
        return [
            process
            for process in find_processes(run.id)
            # The number is missing if the site stopped right after starting the run
            if run.pid is None or process.group == run.pid
        ]

    def _stop_group(self, run: Union[Run, Check], first: signal.Signals) -> None:
        """Ask all processes of a run to stop, and force them after a while."""
        if self._stop_started is None:
            self._stop_started = time.monotonic()
        waited = time.monotonic() - self._stop_started
        patience = self._stop_seconds
        if isinstance(run, Run) and run.is_importing:
            patience = max(patience, IMPORT_STOP_SECONDS)
            # It can miss a signal while it starts, and is only forced after minutes
            if waited >= self._ask_again_at:
                self._ask_again_at = waited + _ASK_AGAIN_SECONDS
                self._signals.discard(first)
        number = signal.SIGKILL if waited >= patience else first
        if number in self._signals and number != signal.SIGKILL:
            return
        for group in {p.group for p in self._members(run)}:
            try:
                os.killpg(group, number)
                self._signals.add(number)
            except ProcessLookupError:
                pass
            except PermissionError:
                logger.warning("Not allowed to stop a run")

    def _finish(self, run: Run, state: str, reason: Optional[str] = None) -> None:
        """Store how a run ended."""
        if run.messages_state == states.QUEUED:
            self._db.update(
                run.id, messages_state=states.CANCELLED, messages_finished_at=now()
            )
        output = self._output_of(run)
        progress = self._follow(run)
        progress.close()
        if not run.upload:
            upload = ("not_requested", None)
        else:
            upload = progress.upload_result()
        self._db.update(
            run.id,
            state=state,
            reason=reason,
            finished_at=now(),
            upload_result=upload[0],
            upload_reason=upload[1],
            events_end=progress.position,
            progress=progress.to_dict(count_set_aside(output) if output else None),
        )
        if run.state == states.RUNNING:
            self._forget()
        self._link(self._find(run.id))
        self._read_issues(self._find(run.id))
        if upload[0] in _UPLOADED and state != states.CANCELLED:
            self._add_check(run.upload_of or run.id)

    def _take_over_recorded(self) -> None:
        """List the runs of the command line that are over."""
        for path in self._folder.glob(f"run_*/{command_line.RECORD_NAME}"):
            folder = path.parent
            if command_line.is_running(folder):
                continue
            is_listed = self._db.get(folder.name) is not None
            if is_listed or self._add_recorded(folder):
                path.unlink()
            else:
                shutil.rmtree(folder)

    def _add_recorded(self, folder: Path) -> bool:
        """List a run of the command line. Returns False if it isn't about this site."""
        id = folder.name
        record = command_line.read_record(folder)
        page = read_events(folder / command_line.EVENTS_NAME, id)
        started = page.events[0] if page.events else {}
        names = started.get("exports")
        # Exports elsewhere can have the same names as those of the site
        if (
            record is None
            or started.get("type") != "run_started"
            or not names
            or record.folder != self._exports_root()
        ):
            return False
        progress = RunProgress()
        for event in page.events:
            progress.add(event)
        progress.close()

        finished = progress.finished
        state, reason = states.FAILED, "stopped_unexpectedly"
        if finished:
            state, reason = _state_of(finished), finished.get("reason")
            if state == states.INTERRUPTED:
                reason = "stopped_from_outside"
            elif state == states.FAILED:
                reason = reason or "exports_failed"
        # The command line doesn't have to be told not to upload if Immich isn't set up
        codes = {warning.get("code") for warning in progress.warnings}
        upload = record.upload and "immich_not_configured" not in codes
        result = progress.upload_result() if upload else ("not_requested", None)
        start = format_time(datetime.fromisoformat(started["time"]))
        end = format_time(datetime.fromisoformat(page.events[-1]["time"]))
        run = self._db.add(
            id,
            names,
            upload,
            "",
            state=state,
            reason=reason,
            created_at=start,
            started_at=start,
            process_started_at=start,
            finished_at=end,
            upload_result=result[0],
            upload_reason=result[1],
            events_end=page.next,
            progress=progress.to_dict(),
            from_command_line=True,
            command_output=str(record.output) if record.output else None,
        )
        self._link(run)
        return True

    def _exports_root(self) -> Optional[Path]:
        """Return the folder whose exports are listed."""
        if self.exports:
            return self.exports.root
        return self.messages.root.resolve() if self.messages else None

    def _delete_temporary_files(self) -> None:
        """Delete what finished runs left in their own temporary folders."""
        for path in self._folder.glob("run_*/temporary"):
            run = self._db.get(path.parent.name)
            if run is None or run.is_over:
                shutil.rmtree(path, ignore_errors=True)
