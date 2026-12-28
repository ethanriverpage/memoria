"""Let the site follow memoria captions, which runs as a process of its own."""

import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

from viewer.private import make_private_file

STATUS_FILE = "captions-status.json"
NAMES_FILE = "caption-names.json"
_LOCK_FILE = "captions.lock"

RUNNING = "running"
WAITING = "waiting"  # For an upload to finish
FINISHED = "finished"
FAILED = "failed"
CANCELLED = "cancelled"

_WRITE_SECONDS = 0.5


class AlreadyRunning(Exception):
    """Another memoria captions uses the same data folder."""


@contextmanager
def only_one(data: Path, patience: float = 2.0) -> Iterator[None]:
    """Let only one memoria captions run per data folder.

    The lock ends with the process, however that ends. So it also says whether the one
    in the status file is still there.

    Args:
        data: Data folder of the site.
        patience: Seconds to try. is_running() takes the lock for a moment as well.

    Raises:
        AlreadyRunning: If there is another one
    """
    try:
        import fcntl
    except ImportError:  # Windows, where the site doesn't start it either
        yield
        return
    make_private_file(data / _LOCK_FILE)
    with open(data / _LOCK_FILE, "w") as file:
        end = time.monotonic() + patience
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise AlreadyRunning from None
                time.sleep(0.05)
        yield


def is_running(data: Path, patience: float = 0) -> bool:
    """Whether memoria captions runs with this data folder."""
    try:
        with only_one(data, patience):
            return False
    except AlreadyRunning:
        return True


class StatusWriter:
    """Writes how far memoria captions is. Holds numbers only, no captions."""

    def __init__(self, data: Path, id: str, action: str, match_names: bool):
        self._path = data / STATUS_FILE
        self._written = 0.0
        self._values: Dict[str, Any] = {
            "id": id,
            "pid": os.getpid(),
            "action": action,
            "match_names": match_names,
            "state": RUNNING,
            "reason": None,
            "done": 0,
            "total": 0,
            "changed": 0,
            "counts": None,
            "started_at": _now(),
            "finished_at": None,
        }
        self._write()

    def update(self, **values: Any) -> None:
        """Change values. They are written at most twice a second."""
        state_changed = "state" in values and values["state"] != self._values["state"]
        self._values.update(values)
        if state_changed or time.monotonic() - self._written >= _WRITE_SECONDS:
            self._write()

    def finish(self, state: str, reason: Optional[str] = None, **values: Any) -> None:
        """Say how it ended."""
        self._values.update(values, state=state, reason=reason, finished_at=_now())
        self._write()

    def _write(self) -> None:
        temporary = self._path.with_suffix(".tmp")
        make_private_file(temporary)
        temporary.write_text(json.dumps(self._values), encoding="utf-8")
        os.replace(temporary, self._path)  # Never half written for the site
        self._written = time.monotonic()


def read_status(data: Path) -> Optional[Dict[str, Any]]:
    """Return what StatusWriter wrote last, or None."""
    try:
        return json.loads((data / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
