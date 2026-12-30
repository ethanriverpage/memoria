"""Records of runs that were started on the command line, for the site to list them.

The run writes its record and its events into a folder of its own in the data folder. It
never opens the database of runs, so it doesn't matter whether the site is running. The
site takes over the record when the run is over, or at its next start.
"""

import json
import logging
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

from common.runs.events import EventSink, JsonlEvents, NullEvents
from common.runs.options import RUN_ID_VARIABLE, RunOptions
from viewer.locks import Locked, file_lock
from viewer.private import make_private_file

logger = logging.getLogger(__name__)

RECORD_NAME = "command-line.json"
EVENTS_NAME = "events.jsonl"
_LOCK_NAME = "command-line.lock"


class Record(NamedTuple):
    """What the events of a run don't say.

    Attributes:
        folder: The folder that its exports are in.
        output: Its output folder, or None if none was chosen.
        upload: Whether it was meant to upload.
    """

    folder: Path
    output: Optional[Path]
    upload: bool


@contextmanager
def recorded_events(data: Path, options: RunOptions) -> Iterator[EventSink]:
    """Record a run during a block, if there is a site that could list it.

    Args:
        data: Data folder of the site. Nothing is created if no site has used it.
        options: What the run does.

    Yields:
        What the events of the run have to go to. Problems never stop the run.
    """
    with ExitStack() as stack:
        events: EventSink = NullEvents()
        try:
            if _is_recordable(options) and (data / "runs.db").is_file():
                events = _start(data, options, stack)
        except (OSError, Locked) as e:
            logger.warning("The web interface won't list this run: %s", e)
        yield events


def _is_recordable(options: RunOptions) -> bool:
    if RUN_ID_VARIABLE in os.environ:
        return False  # Whoever started it follows it already, such as the site
    # With only one of its processors, an export would look as if it was all done
    return bool(options.input_dir or options.originals) and not options.processor


def _start(data: Path, options: RunOptions, stack: ExitStack) -> EventSink:
    folder = data / "runs" / options.run_id
    folder.mkdir(mode=0o700)
    # Held until the process ends, however that happens
    stack.enter_context(file_lock(folder / _LOCK_NAME))
    if options.originals:
        exports = Path(options.originals).resolve()
    else:
        exports = Path(options.input_dir or "").resolve().parent
    record = {
        "folder": str(exports),
        "output": str(Path(options.output).resolve()) if options.output else None,
        "upload": not options.skip_upload,
    }
    # The site only looks at complete records
    temporary = folder / f"{RECORD_NAME}.new"
    make_private_file(temporary)
    temporary.write_text(json.dumps(record), encoding="utf-8")
    temporary.replace(folder / RECORD_NAME)
    return JsonlEvents(folder / EVENTS_NAME, options.run_id)


def is_running(folder: Path) -> bool:
    """Whether the run that recorded itself in a folder still goes on."""
    try:
        with file_lock(folder / _LOCK_NAME):
            return False
    except Locked:
        return True


def read_record(folder: Path) -> Optional[Record]:
    """Return the record in the folder of a run, or None if it can't be read."""
    try:
        values = json.loads((folder / RECORD_NAME).read_text(encoding="utf-8"))
        output = values["output"]
        return Record(
            Path(values["folder"]), Path(output) if output else None, values["upload"]
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
