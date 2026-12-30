"""Start memoria captions from the site, follow it, and show what it found.

It is a detached process with the normal command line, so it goes on if the site stops.
"""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from common.config.env import read_dotenv_file
from common.runs.registry import REPO_ROOT
from viewer.captions import status as states
from viewer.immich import saved_variables
from viewer.runs.manager import RunError

_EXIT_SECONDS = 5.0

MESSAGES = {
    "did_not_start": "Check that memoria's packages are installed, and restart the site.",
    "file_problem": "A file in the data folder can't be used.",
    "immich_refused": "Immich refused the key. It must be allowed to read albums, and to "
    "read and update assets.",
    "immich_unavailable": "Immich didn't answer, or refused too many changes. Try again.",
    "other_account": "The original captions here belong to another Immich account.",
    "stopped_unexpectedly": "It stopped unexpectedly. Start it again to do the rest.",
}


class CaptionJobs:
    """Runs one memoria captions at a time."""

    def __init__(self, data: Path, folder: Path):
        """Prepare it. Nothing runs before start().

        Args:
            data: Data folder of the site.
            folder: Where the site was started. Its .env is used, as on the command line.
        """
        self._data = data
        self._folder = folder
        self._lock = threading.Lock()
        self._child: Optional[subprocess.Popen] = None
        self._id: Optional[str] = None  # Of the child

    def immich_configured(self) -> bool:
        """Whether the URL and key of Immich are set. Doesn't check them."""
        file = self._folder / ".env"
        settings = {**(read_dotenv_file(file) if file.is_file() else {}), **os.environ}
        settings |= saved_variables(self._data, settings)
        return bool(
            settings.get("IMMICH_INSTANCE_URL") and settings.get("IMMICH_API_KEY")
        )

    def start(self, action: str, match_names: bool = False) -> Optional[Dict[str, Any]]:
        """Start a preview, write the names, or put the original captions back.

        Args:
            action: "preview", "apply" or "undo".
            match_names: Also match people by name.

        Raises:
            RunError: If Immich isn't configured, or it is running already
        """
        if not self.immich_configured():
            raise RunError(
                409,
                "IMMICH_NOT_CONFIGURED",
                "Immich isn't set up. Connect it in Settings.",
            )
        with self._lock:
            if self._is_busy():
                raise RunError(
                    409, "ALREADY_RUNNING", "Captions are being worked on already."
                )
            id = f"captions_{uuid4().hex[:12]}"
            command = [sys.executable, str(REPO_ROOT / "memoria.py"), "captions"]
            command += ["--data", str(self._data), "--status-id", id]
            if action != "preview":
                command.append("--apply")
            if action == "undo":
                command.append("--undo")
            elif match_names:
                command.append("--match-names")
            self._id = id
            self._child = subprocess.Popen(
                command,
                cwd=self._folder,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return self._describe()

    def current(self) -> Optional[Dict[str, Any]]:
        """Return the job that is running, or else the last one."""
        with self._lock:
            return self._describe()

    def cancel(self) -> Optional[Dict[str, Any]]:
        """Stop the job. What it changed so far stays.

        Raises:
            RunError: If there is none, or it can't be stopped yet
        """
        with self._lock:
            job = states.read_status(self._data)
            if not job or job["finished_at"] or not states.is_running(self._data):
                raise RunError(409, "NOT_RUNNING", "There is nothing to stop.")
            # The lock says that the process that wrote the file is still there
            try:
                os.kill(job["pid"], signal.SIGINT)
            except ProcessLookupError:
                pass
            return self._describe()

    def names(self) -> Dict[str, List[Any]]:
        """Return who gets a name and who was left alone, from the last finished job."""
        try:
            text = (self._data / states.NAMES_FILE).read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"renames": [], "unclear": [], "unknown": []}
        return json.loads(text)

    def renamed(self) -> int:
        """Return how many captions can be put back."""
        path = self._data / "captions.db"
        if not path.is_file():
            return 0
        try:
            with closing(
                sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)
            ) as db:
                return db.execute("SELECT COUNT(*) FROM captions").fetchone()[0]
        except sqlite3.Error:
            return 0

    def _is_busy(self) -> bool:
        job = states.read_status(self._data)
        # A process needs a moment to exit after it said that it is done
        patience = _EXIT_SECONDS if job and job["finished_at"] else 0
        if self._child and job and job["id"] == self._id:
            try:
                self._child.wait(patience)
            except subprocess.TimeoutExpired:
                return True
        return self._child_is_alive() or states.is_running(self._data, patience)

    def _child_is_alive(self) -> bool:
        return self._child is not None and self._child.poll() is None

    def _describe(self) -> Optional[Dict[str, Any]]:
        # In this order: a job that ends in between has written its last status
        alive = self._child_is_alive()
        running = alive or states.is_running(self._data)
        job = states.read_status(self._data)
        if self._child and (job is None or job["id"] != self._id):
            if alive:
                return {
                    "id": self._id,
                    "state": "starting",
                    "reason": None,
                    "message": None,
                    "finished_at": None,
                }
            if not running:
                return _with_message(
                    {
                        "id": self._id,
                        "state": states.FAILED,
                        "reason": "did_not_start",
                        "finished_at": None,
                    }
                )
        if job is None:
            return None
        if not job["finished_at"] and not running:
            job.update(state=states.FAILED, reason="stopped_unexpectedly")
        del job["pid"]
        return _with_message(job)


def _with_message(job: Dict[str, Any]) -> Dict[str, Any]:
    return {**job, "message": MESSAGES.get(job["reason"] or "")}
