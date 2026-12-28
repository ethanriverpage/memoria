"""Stands in for memoria.py import-messages. Adds one message, then does as told.

The variable IMPORT_TEST_MODE says what: "wait" for a file "continue" in the folder of
the run or for a cancel, "crash", "fail", or "deaf" to miss signals while
it starts.
"""

import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from viewer.pipeline.coordinator import ImportCoordinator  # noqa: E402
from viewer.runs.import_step import main  # noqa: E402

if os.environ["IMPORT_TEST_MODE"] == "deaf":
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    Path("starting").touch()
    time.sleep(0.5)

process_batch = ImportCoordinator._process_batch


def process_slowly(self, *args) -> None:
    process_batch(self, *args)
    mode = os.environ["IMPORT_TEST_MODE"]
    if mode == "crash":
        os._exit(1)
    if mode == "fail":
        raise ValueError(f"Bad file {self.import_root}/x")
    while not self._cancel_requested and not Path("continue").exists():
        time.sleep(0.02)


ImportCoordinator.BATCH_SIZE = 1
ImportCoordinator._process_batch = process_slowly
sys.exit(main(sys.argv[1:]))
