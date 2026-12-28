"""Find the processes of a run.

Process IDs are reused, so they don't prove that a run is alive. Each run gets an
environment variable with its ID as well, which all its worker processes inherit and
no unrelated process has.
"""

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterator, List, NamedTuple, Tuple

from common.runs.options import RUN_ID_VARIABLE


class Process(NamedTuple):
    pid: int
    group: int


class ProcessListError(Exception):
    """The processes of this computer can't be listed."""


def find_processes(run_id: str) -> List[Process]:
    """List the running processes that belong to a run.

    Raises:
        ProcessListError: If it isn't known whether there are any
    """
    marker = f"{RUN_ID_VARIABLE}={run_id}"
    processes = _from_proc() if sys.platform == "linux" else _from_ps()
    return [
        process
        for process, environment in processes
        if marker in environment and process.pid != os.getpid()
    ]


def _from_proc(root: Path = Path("/proc")) -> Iterator[Tuple[Process, List[str]]]:
    try:
        paths = [p for p in root.iterdir() if p.name.isdigit()]
    except OSError as e:
        raise ProcessListError from e
    for path in paths:
        try:
            # The name in the brackets can contain anything
            stat = (path / "stat").read_text(errors="replace").rpartition(")")[2]
            environment = (path / "environ").read_bytes()
        except OSError:
            continue  # It has ended or belongs to someone else
        state, _parent, group = stat.split()[:3]
        if state not in "ZX":
            yield (
                Process(int(path.name), int(group)),
                environment.decode(errors="replace").split("\0"),
            )


def _from_ps() -> Iterator[Tuple[Process, List[str]]]:
    try:
        # -E adds the environment of the user's own processes to the command
        output = subprocess.run(
            ["/bin/ps", "-A", "-E", "-ww", "-o", "pid=,pgid=,stat=,command="],
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        # Without the original error, which could hold an environment
        raise ProcessListError from None
    for line in output.decode(errors="replace").splitlines():
        match = re.match(r"\s*(\d+)\s+(\d+)\s+(\S+)\s+(.*)", line)
        if match and not match[3].startswith("Z"):
            yield Process(int(match[1]), int(match[2])), match[4].split(" ")
