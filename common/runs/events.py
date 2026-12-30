"""Report what a run is doing, as one JSON object per line.

Events hold counts, processor names, export folder names and album names. They never
hold message text, contact names, media file names or the text of an exception, which
can contain any of those. See docs/Run-Events.md for every event and field.
"""

import json
import logging
import os
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Any, Dict, Iterator, List, Optional, Protocol, Union

from common.output.activity import listening

logger = logging.getLogger(__name__)

EVENT_VERSION = 1

# Seconds between two progress events of the same processor
PROGRESS_INTERVAL = 0.5

WARNINGS = {
    "catalog_failed": "Could not list the files of an export, so its duplicates "
    "may be kept.",
    "consolidation_failed": "Could not process these exports together.",
    "details_not_added": "Some photos may lack a caption or the exact time from another "
    "copy.",
    "export_failed": "An export stopped with an error.",
    "immich_auth_failed": "Immich refused the connection, so nothing is uploaded.",
    "immich_cli_missing": "The Immich command line tool is not installed, so nothing "
    "is uploaded.",
    "immich_not_configured": "Immich is not configured, so nothing is uploaded.",
    "no_processor_matched": "No processor recognizes this export.",
    "no_upload_targets": "There is nothing to upload.",
    "output_not_writable": "Could not create the output folder.",
    "preprocessing_failed": "Could not prepare an export.",
    "processor_not_in_export": "The chosen processor does not match this export.",
    "tagging_failed": "Files were uploaded, but could not be tagged with their "
    "platform.",
    "upload_check_failed": "Immich could not say which files it already has, so this "
    "album is not complete.",
    "upload_memory_failed": "The list of earlier uploads could not be used, so this "
    "album is not complete.",
    "upload_not_attempted": "Files were processed, but not uploaded.",
    "uploads_unfinished": "Uploads were still running after an hour and were stopped.",
}


class EventSink(Protocol):
    """Receives events. emit must never raise.

    A sink is sent to worker processes in parallel runs, so it must be picklable.
    """

    enabled: bool

    def emit(self, type: str, **fields: Any) -> None:
        """Report an event."""


class NullEvents:
    """Ignores all events."""

    enabled = False

    def emit(self, type: str, **fields: Any) -> None:
        """Do nothing."""


class JsonlEvents:
    """Appends events to a file.

    Each event is a single write to a file opened for appending, so lines from
    several threads and processes don't mix. Nothing stays open between events,
    which makes the sink safe to pickle and to use after a fork.
    """

    enabled = True

    def __init__(self, path: Union[str, Path], run_id: str):
        self.path = os.path.abspath(path)
        self.run_id = run_id
        self._warned = False

    def emit(self, type: str, **fields: Any) -> None:
        """Append an event. If that fails, say so once and carry on."""
        try:
            event = {
                "v": EVENT_VERSION,
                "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "run_id": self.run_id,
                "type": type,
                **fields,
            }
            line = json.dumps(event, ensure_ascii=True) + "\n"
            self._append(line.encode("ascii"))
        except Exception as e:
            if not self._warned:
                self._warned = True
                logger.error(
                    "Could not write to the events file %s: %s. The run continues.",
                    self.path,
                    e,
                )

    def _append(self, data: bytes) -> None:
        # O_NONBLOCK: opening a pipe that nobody reads must not stop the run
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(self.path, flags, 0o600)
        try:
            written = os.write(fd, data)
            if written != len(data):
                # Close the broken line, so that the next event gets its own
                os.write(fd, b"\n")
                raise OSError("the disk may be full")
        finally:
            os.close(fd)


class SeveralEvents:
    """Passes events on to several sinks."""

    def __init__(self, *sinks: EventSink):
        self._sinks = [sink for sink in sinks if sink.enabled]
        self.enabled = bool(self._sinks)

    def emit(self, type: str, **fields: Any) -> None:
        """Report an event to all of them."""
        for sink in self._sinks:
            sink.emit(type, **fields)


def warn(events: EventSink, code: str, **fields: Any) -> None:
    """Report a problem that doesn't stop the run."""
    events.emit("warning", code=code, message=WARNINGS[code], **fields)


class ActivityReporter:
    """Turns the activity of one processor into progress events.

    Sends at most one event per PROGRESS_INTERVAL. The latest progress is never
    lost: it follows once the interval is over, even if nothing else happens.
    """

    def __init__(self, events: EventSink, **fields: Any):
        self._events = events
        self._fields = fields
        self._lock = threading.Lock()
        self._last_sent: Optional[float] = None
        self._pending: Optional[Dict[str, Any]] = None
        self._timer: Optional[threading.Timer] = None
        self._closed = False
        self.files: Optional[Dict[str, int]] = None

    def on_progress(
        self, step: str, action: str, done: int, total: Optional[int]
    ) -> None:
        """Report how far a step is."""
        with self._lock:
            if self._closed:
                return
            self._pending = {
                "step": step.lower(),
                "action": action,
                "done": done,
                "total": total,
            }
            wait = 0.0
            if self._last_sent is not None:
                wait = self._last_sent + PROGRESS_INTERVAL - monotonic()
            if wait <= 0:
                self._send()
            elif self._timer is None:
                self._timer = threading.Timer(wait, self._on_timer)
                self._timer.daemon = True
                self._timer.start()

    def on_summary(self, success: int, failed: int, total: int) -> None:
        """Add up the files of a processor, which may work through several folders."""
        if self.files is None:
            self.files = {"succeeded": 0, "failed": 0, "total": 0}
        self.files["succeeded"] += success
        self.files["failed"] += failed
        self.files["total"] += total

    def close(self) -> None:
        """Send what is still waiting, and nothing after that."""
        with self._lock:
            self._closed = True
            self._send()

    def _on_timer(self) -> None:
        with self._lock:
            self._timer = None
            self._send()

    def _send(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._pending is not None:
            self._events.emit("progress", **self._fields, **self._pending)
            self._pending = None
            self._last_sent = monotonic()


@contextmanager
def report_activity(events: EventSink, **fields: Any) -> Iterator[ActivityReporter]:
    """Send progress events for the work done in a with block."""
    reporter = ActivityReporter(events, **fields)
    if not events.enabled:
        yield reporter
        return
    try:
        with listening(reporter):
            yield reporter
    finally:
        reporter.close()


class ProcessorEvents:
    """Reports the start, progress and end of one processor on one export.

    A processor may do its work in several steps, in different processes. Call
    start() before the first step and finish() after the last one.
    """

    def __init__(
        self,
        events: EventSink,
        processor: str,
        export: Optional[str] = None,
        exports: Optional[List[str]] = None,
    ):
        """Set export, or exports if the processor handles several together."""
        self._events = events
        self._fields: Dict[str, Any] = {"export": export, "processor": processor}
        self._exports = exports
        self._files: Optional[Dict[str, int]] = None
        self._finished = False

    def start(self) -> None:
        """Report that the processor starts."""
        extra = {"exports": self._exports} if self._exports else {}
        self._events.emit("processor_started", **self._fields, **extra)

    @contextmanager
    def activity(self) -> Iterator[None]:
        """Report the progress of the work in a with block, and count its files."""
        with report_activity(self._events, **self._fields) as reporter:
            try:
                yield
            finally:
                self._files = reporter.files

    def finish(self, status: str) -> None:
        """Report that the processor is done. Only the first call counts.

        Args:
            status: succeeded, failed or interrupted.
        """
        if self._finished:
            return
        self._finished = True
        self._events.emit(
            "processor_finished", **self._fields, status=status, files=self._files
        )
