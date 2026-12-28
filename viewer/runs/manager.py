"""Start, follow and stop runs of memoria.

Every run is a detached process that uses the normal command line, so it goes on if
the site stops. The site follows it through its events file and its processes, and
finds both again after a restart.
"""

import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import IO, Any, Dict, List, Optional, Set, Tuple, Union

from common.config.env import read_dotenv_file
from common.runs.options import RUN_ID_VARIABLE, new_run_id
from common.runs.registry import REPO_ROOT
from common.runs.uploads import is_processed_output, list_upload_only_albums
from viewer.runs import store as states
from viewer.runs.exports import ExportError, ExportFolder
from viewer.runs.problems import count_set_aside, summarize_problems
from viewer.runs.processes import Process, ProcessListError, find_processes
from viewer.runs.progress import EventPage, RunProgress, read_events
from viewer.runs.store import Check, Run, RunStore, now

logger = logging.getLogger(__name__)

STOP_SECONDS = 15.0

# What to tell the user about each reason
MESSAGES = {
    "did_not_start": "memoria stopped before it could start. Run the same export from "
    "the command line to see why.",
    "stopped_unexpectedly": "memoria stopped unexpectedly. Try again. If it happens "
    "again, check for free memory and disk space.",
    "site_was_stopped": "The run ended while the site was not running, so it isn't "
    "known how far it got. Start it again.",
    "stopped_from_outside": "The run was stopped from outside the site.",
    "export_unavailable": "An export is no longer available. Check the exports folder.",
    "output_not_writable": "The output folder can't be written. Check that it exists, "
    "has free space and can be changed by memoria.",
    "not_enough_space": "There isn't enough free space in the output folder for a "
    "copy of this run's exports. Free up space, then start it again.",
    "output_missing": "The output is no longer in the output folder. Run the export "
    "again.",
    "exports_failed": "Check that the export is complete and not damaged, then start "
    "it again.",
    "input_not_found": "An export is no longer available. Check the exports folder.",
    "input_not_a_folder": "An export is not a folder.",
    "no_exports_found": "There was nothing to process.",
    "unexpected_error": "memoria stopped because of an unexpected error. Run the same "
    "export from the command line to see the details.",
}


CHECK_MESSAGES = {
    "did_not_start": "The check could not start. Try again.",
    "files_unreadable": "Some files or folders of the output can't be read. Make sure "
    "that the site may read them, then check again.",
    "immich_auth_failed": "Immich refused the key. Make sure that it is right and has "
    "all permissions, then check again.",
    "immich_not_configured": "Immich is not configured. Set IMMICH_INSTANCE_URL and "
    "IMMICH_API_KEY where the site runs, then check again.",
    "immich_unavailable": "Immich didn't answer for every file. Make sure that it is "
    "running, then check again.",
    "memory_unavailable": "The list of earlier uploads can't be read. Look at the file "
    "at UPLOAD_DATABASE_PATH where the site runs, then check again.",
    "nothing_to_check": "The output has no files that belong in Immich.",
    "output_missing": "The output is no longer in the output folder.",
    "output_unreadable": "The output can't be read. Make sure that its drive is "
    "connected and that the site may read it, then check again.",
    "site_was_stopped": "The check ended while the site was not running. Check again.",
    "stopped_from_outside": "The check was stopped from outside the site. Check again.",
    "stopped_unexpectedly": "The check stopped unexpectedly. Check again.",
    "unexpected_error": "The check stopped because of an unexpected error. Use "
    "--check-uploaded on the command line to see the details.",
}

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


class RunError(Exception):
    """A request about a run can't be done. The message is meant for the user."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


class DataFolderInUse(Exception):
    """Another site looks after the runs in this data folder."""


def _set_aside(run: Run) -> Optional[int]:
    return run.progress["files"].get("set_aside") if run.progress else None


class RunManager:
    """Runs exports one at a time, in the order they were asked for."""

    def __init__(
        self,
        data: Path,
        exports: Path,
        output: Path,
        env_file: Optional[Path] = None,
        poll_seconds: float = 1.0,
        stop_seconds: float = STOP_SECONDS,
    ):
        """Prepare the manager. Nothing runs before start().

        Args:
            data: Folder for runs.db and the files of each run.
            exports: Folder with the exports.
            output: Folder that gets a folder with the output of each run.
            env_file: File with more settings, such as the Immich key.
            poll_seconds: How often to check on a run.
            stop_seconds: How long a run may take to stop before it is forced to.
        """
        self.exports = ExportFolder(exports)
        self._data = data
        self._folder = data / "runs"
        self._output = output.resolve()
        self._env_file = env_file
        self._poll_seconds = poll_seconds
        self._stop_seconds = stop_seconds

        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stopping = False
        self._thread: Optional[threading.Thread] = None
        self._lock_file: Optional[IO[str]] = None
        self._store: Optional[RunStore] = None
        self._forget()

    def _forget(self) -> None:
        """Reset what is only known about the current run."""
        self._child: Optional[subprocess.Popen] = None
        self._progress: Dict[str, RunProgress] = {}
        self._seen_alive = False
        self._stop_started: Optional[float] = None
        self._signals: Set[int] = set()

    # Life of the site

    def start(self) -> None:
        """Take over the runs of the data folder and start working.

        Raises:
            DataFolderInUse: If another site already does this
        """
        import fcntl

        self._folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_file = open(self._data / "runs.lock", "w")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_file.close()
            raise DataFolderInUse from None
        self._lock_file = lock_file
        self._store = RunStore(self._data / "runs.db")
        self._stopping = False
        self._forget()
        self._thread = threading.Thread(target=self._work, name="runs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop looking after the runs. The current one goes on by itself."""
        self._stopping = True
        self._wake.set()
        if self._thread:
            self._thread.join()
            self._thread = None
        if self._store:
            self._store.close()
            self._store = None
        if self._lock_file:
            self._lock_file.close()
            self._lock_file = None

    # Requests

    def immich_configured(self) -> bool:
        """Whether the URL and key of Immich are set. Doesn't check them."""
        settings = self._settings()
        return bool(
            settings.get("IMMICH_INSTANCE_URL") and settings.get("IMMICH_API_KEY")
        )

    def free_space(self) -> Optional[int]:
        """Return the free bytes in the output folder, or None if it isn't known."""
        try:
            return shutil.disk_usage(self._output).free
        except OSError:
            return None

    def create(self, names: List[str], upload: bool = False) -> Dict[str, Any]:
        """Add a run to the queue.

        Raises:
            RunError: If an export can't be used, or Immich is not configured
        """
        names = list(dict.fromkeys(names))
        if not names:
            raise RunError(422, "NO_EXPORTS", "Choose at least one export.")
        if upload:
            self._require_immich()
        for name in names:
            try:
                self.exports.resolve(name)
            except ExportError as e:
                status = 404 if e.code == "EXPORT_NOT_FOUND" else 409
                raise RunError(status, e.code, str(e)) from None
        id = new_run_id()
        output = f"{datetime.now():%Y-%m-%d_%H%M%S}_{id[-6:]}"
        with self._lock:
            run = self._db.add(id, names, upload, output)
            result = self._describe(run)
        self._wake.set()
        return result

    def upload_again(self, id: str) -> Dict[str, Any]:
        """Add a run that uploads the output of an earlier one, without processing.

        Raises:
            RunError: If the run has nothing to upload again, or Immich is not configured
        """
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
        output = self._output / run.output
        if any(output.glob("*_consolidated")):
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
        self._require_immich()
        with self._lock:
            run = self._find(id)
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
            if not self._add_check(original):
                raise RunError(
                    409, "ALREADY_CHECKING", "This output is already being checked."
                )
        self._wake.set()
        return self.get(id)

    def cancel_check(self, id: str) -> Dict[str, Any]:
        """Cancel the check of the output of a run. Returns the run.

        Raises:
            RunError: If there is no check that could be cancelled
        """
        with self._lock:
            run = self._find(id)
            check = self._db.last_check(run.upload_of or run.id)
            if (
                check is None
                or check.is_over
                or (
                    check.state == states.RUNNING
                    and not check.cancel_requested_at
                    and self._follow(check).finished
                )
            ):
                raise RunError(409, "CHECK_IS_OVER", "The check is already over.")
            if not check.cancel_requested_at:
                self._db.update_check(check.id, cancel_requested_at=now())
            if check.state == states.QUEUED:
                self._finish_check(check, states.CANCELLED)
        self._wake.set()
        return self.get(id)

    def _add_check(self, original: str) -> bool:
        """Queue a check, unless there is one already. Returns whether it did."""
        last = self._db.last_check(original)
        if last and not last.is_over:
            return False
        self._db.add_check(f"check_{new_run_id()[-12:]}", original)
        return True

    def _can_check(self, run: Run) -> Optional[str]:
        """Return "available" or "output_missing", or None if nothing was uploaded."""
        runs = self._db.runs_of(run.upload_of or run.id)
        if not run.is_over or not any(r.upload_result in _UPLOADED for r in runs):
            return None
        return "available" if self._has_output(run) else "output_missing"

    def _has_output(self, run: Run) -> bool:
        output = self._output / run.output
        try:
            return output.is_dir() and is_processed_output(output)
        except OSError:
            return True  # It is there. The check says that it can't be read

    def _require_immich(self) -> None:
        if not self.immich_configured():
            raise RunError(
                409,
                "IMMICH_NOT_CONFIGURED",
                "Immich is not configured. Set IMMICH_INSTANCE_URL and "
                "IMMICH_API_KEY, or process without uploading.",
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
            result["can_check"] = self._can_check(run)
            later = self._db.last_upload_of(original)
            if later and later.number > run.number:
                result["later_upload"] = self._describe(later)
            else:
                result["later_upload"] = None
        result["upload_again"] = self._upload_again(run)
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
        return summarize_problems(self._output / run.output)

    def last_runs(self) -> Dict[str, Dict[str, Any]]:
        """Return the newest run of each export."""
        with self._lock:
            return {
                export: self._describe(run)
                for export, run in self._db.last_by_export().items()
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
        last_check = self._db.last_check(run.upload_of or run.id)
        return {
            "id": run.id,
            "state": run.state,
            "exports": run.exports,
            "upload": run.upload,
            "upload_of": run.upload_of,
            "upload_result": run.upload_result,
            "upload_reason": run.upload_reason,
            "files_set_aside": _set_aside(run) or 0,
            "files_missing": missing,
            "files_expected": expected,
            "is_checking": last_check is not None and not last_check.is_over,
            "reason": run.reason,
            "message": MESSAGES.get(run.reason) if run.reason else None,
            "runs_ahead": ahead,
            # Checks are short, so they go first
            "waits_for_check": run.state == states.QUEUED
            and bool(self._db.active_checks()),
            "cancelling": bool(run.cancel_requested_at) and not run.is_over,
            "created_at": run.created_at,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
            "output": run.output if run.started_at else None,
            "output_is_partial": run.started_at is not None
            and run.is_over
            and not run.upload_of
            and run.state != states.SUCCEEDED,
        }

    def _describe_check(self, check: Check) -> Dict[str, Any]:
        """Return a check for the API."""
        is_running = check.state == states.RUNNING
        return {
            "id": check.id,
            "state": check.state,
            "status": check.status,
            "reason": check.reason,
            "message": CHECK_MESSAGES.get(check.reason or ""),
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
        try:
            self._count_older_runs()
        except Exception:
            logger.exception("Counting the files of older runs failed")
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
            if current:
                self._look_after(current)
            self._delete_temporary_files()
        while not self._stopping:
            with self._lock:
                if self._current():
                    return
                check = next(iter(self._db.active_checks()), None)
                if check:
                    if self._launch_check(check):
                        return
                    continue
                run = next(iter(self._db.active()), None)
            if run is None:
                return
            # Large exports take a while to look through: requests don't wait for it
            paths, problem = self._look_at_exports(run)
            with self._lock:
                run = self._find(run.id)
                if run.state != states.QUEUED:  # Cancelled meanwhile
                    continue
                if self._db.active_checks():  # Asked for meanwhile
                    continue
                if problem:
                    self._finish(run, states.FAILED, problem)
                elif self._launch(run, paths):
                    return

    def _current(self) -> Union[Run, Check, None]:
        """Return the run or check that is running. There is only one at a time."""
        active = [*self._db.active_checks(), *self._db.active()]
        return next((i for i in active if i.state == states.RUNNING), None)

    def _look_at_exports(self, run: Run) -> Tuple[List[Path], Optional[str]]:
        """Return the folders of the exports, or the reason why they can't be used."""
        if run.upload_of:
            # Neither the exports nor more space are needed
            if list_upload_only_albums(self._output / run.output):
                return [], None
            return [], "output_missing"
        try:
            paths = [self.exports.resolve(name) for name in run.exports]
        except ExportError:
            return [], "export_unavailable"
        free = self.free_space()
        # The output has a copy of every file
        if free is not None and sum(map(self.exports.size, paths)) > free:
            return [], "not_enough_space"
        return paths, None

    def _launch(self, run: Run, paths: List[Path]) -> bool:
        """Start a queued run. Returns whether it is running now."""
        folder = self._folder / run.id
        output = self._output / run.output
        if not run.upload_of:
            try:
                output.mkdir()
            except OSError:
                self._finish(run, states.FAILED, "output_not_writable")
                return False
        try:
            folder.mkdir(mode=0o700)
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

    def _launch_check(self, check: Check) -> bool:
        """Start a queued check. Returns whether it is running now."""
        run = self._find(check.run_id)
        if not self._has_output(run):
            self._finish_check(check, states.FAILED, "output_missing")
            return False
        try:
            (self._folder / check.id).mkdir(mode=0o700)
            source = ["--check-uploaded", str(self._output / run.output)]
            self._start_process(check, self._command(check, source))
        except OSError:
            logger.exception("Can't start a check")
            self._finish_check(check, states.FAILED, "did_not_start")
            return False
        return True

    def _start_process(self, item: Union[Run, Check], command: List[str]) -> None:
        self._forget()
        # Stored first, so that nothing is ever started twice
        self._save(item, state=states.RUNNING, started_at=now())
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
            return command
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
        from_file = read_dotenv_file(self._env_file) if self._env_file else {}
        return {**from_file, **os.environ}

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
            if run.cancel_requested_at:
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
        else:
            self._conclude(run)

    def _conclude(self, run: Run) -> None:
        """Judge a run whose processes are gone."""
        progress = self._follow(run)
        finished = progress.finished
        if run.cancel_requested_at:
            self._finish(run, states.CANCELLED)
        elif finished:
            state = {
                "succeeded": states.SUCCEEDED,
                "interrupted": states.INTERRUPTED,
            }.get(finished.get("status", ""), states.FAILED)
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
        counts = {key: event[key] for key in _CHECK_COUNTS if key in event}
        self._db.update_check(
            check.id,
            state=state,
            reason=reason,
            finished_at=now(),
            status=event.get("status"),
            counts=counts or None,
        )
        if check.state == states.RUNNING:
            self._forget()
        # The log can have names of files, and nothing in there is needed again
        shutil.rmtree(self._folder / check.id, ignore_errors=True)

    def _members(self, run: Union[Run, Check]) -> List[Process]:
        """List the live processes of a run, and only those."""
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
        number = signal.SIGKILL if waited >= self._stop_seconds else first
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
            progress=progress.to_dict(count_set_aside(self._output / run.output)),
        )
        if run.state == states.RUNNING:
            self._forget()
        if upload[0] in _UPLOADED and state != states.CANCELLED:
            self._add_check(run.upload_of or run.id)

    def _count_older_runs(self) -> None:
        """Count the files that were set aside in runs from before this was stored."""
        for run in self._db.without_set_aside():
            if self._stopping:
                return
            counts = count_set_aside(self._output / run.output)
            assert run.progress is not None
            files = {**run.progress["files"], "set_aside": sum(counts.values())}
            self._db.update(run.id, progress={**run.progress, "files": files})

    def _delete_temporary_files(self) -> None:
        """Delete what finished runs left in their own temporary folders."""
        for path in self._folder.glob("run_*/temporary"):
            run = self._db.get(path.parent.name)
            if run is None or run.is_over:
                shutil.rmtree(path, ignore_errors=True)
