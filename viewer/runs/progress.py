"""What the events of a run say about it (see docs/Run-Events.md)."""

import json
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

_UPLOAD_OFF = ("immich_not_configured", "immich_cli_missing", "immich_auth_failed")
# Problems that keep files from being uploaded
_UPLOAD_GAPS = (
    "upload_not_attempted",
    "uploads_unfinished",
    "export_failed",
    "preprocessing_failed",
    "output_not_writable",
    "no_processor_matched",
    "processor_not_in_export",
)


class EventPage(NamedTuple):
    events: List[Dict[str, Any]]
    next: int  # Position to continue from
    finished: bool  # Whether the last event is the end of the run


def read_events(
    path: Path,
    run_id: str,
    since: int = 0,
    end: Optional[int] = None,
    limit: Optional[int] = None,
) -> EventPage:
    """Read the events of one run.

    Args:
        path: File with the events.
        run_id: Events of other runs are left out.
        since: Position from an earlier page, or 0.
        end: Position where the run ended, if it has.
        limit: Most events to return.

    Returns:
        The events up to the end of the run. A line that is still being written is
        left for the next page.
    """
    events: List[Dict[str, Any]] = []
    position = since
    try:
        with path.open("rb") as f:
            if since > 0:
                f.seek(since - 1)
                if f.read(1) not in (b"\n", b""):  # Not a position from a page
                    f.readline()
                    position = f.tell()
            while limit is None or len(events) < limit:
                if end is not None and position >= end:
                    break
                line = f.readline()
                if not line.endswith(b"\n"):
                    break
                position = f.tell()
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict) or event.get("run_id") != run_id:
                    continue
                events.append(event)
                if event.get("type") == "run_finished":
                    return EventPage(events, position, True)
    except OSError:
        pass  # There is no file until the first event
    return EventPage(events, position, False)


def read_checks(path: Path, run_id: str) -> Tuple[Set[str], Set[str]]:
    """Return the exports whose files a run could account for, and all others.

    The others are missing if the run was stopped before it checked them.
    """
    complete: Set[str] = set()
    incomplete: Set[str] = set()
    for event in read_events(path, run_id).events:
        if event.get("type") == "export_checked":
            is_complete = event.get("status") == "complete"
            (complete if is_complete else incomplete).update(event.get("exports") or ())
    return complete, incomplete


class RunProgress:
    """Adds up the events of a run."""

    def __init__(self) -> None:
        self.position = 0
        self.started = False
        self.finished: Optional[Dict[str, Any]] = None
        self.current: Optional[Dict[str, Any]] = None
        self.processors: List[Dict[str, Any]] = []
        self.uploads: List[Dict[str, Any]] = []
        self.warnings: List[Dict[str, Any]] = []
        self.checked: Optional[Dict[str, Any]] = None  # The result of a check
        self.accounts: List[Dict[str, Any]] = []  # What is known of all files
        self.copies: Optional[Dict[str, Any]] = None  # The copies that were found

    def follow(self, path: Path, run_id: str) -> None:
        """Take in the events that were added since the last time."""
        if self.finished is None:
            page = read_events(path, run_id, self.position)
            self.position = page.next
            for event in page.events:
                self.add(event)

    def add(self, event: Dict[str, Any]) -> None:
        """Take in one event."""
        kind = event.get("type")
        if kind == "run_started":
            self.started = True
        elif kind == "processor_started":
            self.processors.append(
                {
                    "export": event.get("export"),
                    "exports": event.get("exports"),
                    "processor": event.get("processor"),
                    "status": "running",
                    "progress": None,
                    "files": None,
                }
            )
        elif kind == "progress":
            step = {k: event.get(k) for k in ("step", "action", "done", "total")}
            self.current = {
                "export": event.get("export"),
                "processor": event.get("processor"),
                **step,
            }
            processor = self._processor(event)
            if processor:
                processor["progress"] = step
        elif kind == "processor_finished":
            processor = self._processor(event)
            if processor:
                processor.update(
                    status=event.get("status"), files=event.get("files"), progress=None
                )
            self.current = None
        elif kind == "upload_started":
            if self.current and self.current["processor"] is None:
                self.current = None  # Comparing with Immich is over
            self.uploads.append(
                {
                    "album": event.get("album"),
                    "processor": event.get("processor"),
                    "files": event.get("files"),
                    "status": "running",
                }
            )
        elif kind == "upload_finished":
            for upload in reversed(self.uploads):
                if (upload["album"], upload["status"]) == (
                    event.get("album"),
                    "running",
                ):
                    upload["status"] = event.get("status")
                    # Missing if the run didn't compare its files with Immich
                    for key in ("new", "already_uploaded", "in_trash", "unsupported"):
                        if isinstance(event.get(key), int):
                            upload[key] = event[key]
                    break
        elif kind == "warning":
            fields = ("code", "message", "export", "exports", "processor", "album")
            self.warnings.append({k: event[k] for k in fields if k in event})
        elif kind == "export_checked":
            self.current = None
            fields = (
                "exports",
                "status",
                "unaccounted",
                "unreadable_folders",
                "left_out",
            )
            self.accounts.append({k: event.get(k) for k in fields})
        elif kind == "output_checked":
            self.checked = event
        elif kind == "copies_found":
            self.copies = event
        elif kind == "run_finished":
            self.finished = event
            self.close()

    def close(self) -> None:
        """Mark what is still open as interrupted, as nothing more follows."""
        self.current = None
        for item in self.processors + self.uploads:
            if item["status"] == "running":
                item["status"] = "interrupted"
            if "progress" in item:
                item["progress"] = None

    def _processor(self, event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        key = event.get("export"), event.get("processor")
        for item in reversed(self.processors):
            if (item["export"], item["processor"]) == key:
                return item
        return None

    def to_dict(self, set_aside: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
        """Return the progress for the API.

        Args:
            set_aside: Number of processed files that each processor took out again,
                once the run is over.
        """
        set_aside = set_aside or {}
        names = [p["processor"] for p in self.processors]
        for processor in self.processors:
            name = processor["processor"]
            # With several exports it isn't known which of them the files are from
            if processor["files"] and names.count(name) == 1:
                processor["files"]["set_aside"] = set_aside.get(name, 0)
        files = [p["files"] for p in self.processors if p["files"]]
        return {
            "current": self.current,
            "processors": self.processors,
            "uploads": self.uploads,
            "warnings": self.warnings,
            "files": {
                key: sum(f.get(key) or 0 for f in files)
                for key in ("succeeded", "failed", "total")
            }
            | {
                "set_aside": sum(set_aside.values()),
                "unaccounted": sum(a["unaccounted"] or 0 for a in self.accounts),
            },
            "accounts": self.accounts,
        }

    def upload_result(self) -> Tuple[str, Optional[str]]:
        """Judge the uploads of a run that has ended and was meant to upload.

        The exit code and the status of a run don't tell, as failed uploads don't
        change them.

        Returns:
            Tuple of (result, reason). reason is the code of a warning,
            "upload_failed", "processing_failed" or "run_not_finished", or None if
            everything was uploaded.
        """
        codes = {w.get("code") for w in self.warnings}
        finished = self.finished or {}
        if not self.uploads:
            if finished.get("reason") == "nothing_to_upload":
                return "not_attempted", "no_upload_targets"
            for code in (*_UPLOAD_OFF, *_UPLOAD_GAPS, "no_upload_targets"):
                if code in codes:
                    return "not_attempted", code
            if self._processor_failed():
                return "not_attempted", "processing_failed"
            if not finished:
                return "not_attempted", "run_not_finished"
            return "not_attempted", "upload_not_attempted"

        if (
            not finished
            or finished.get("status") == "interrupted"
            or finished.get("reason")
        ):
            return "incomplete", "run_not_finished"
        for code in _UPLOAD_GAPS:
            if code in codes:
                return "incomplete", code
        if finished.get("uploads_failed") or any(
            u["status"] != "succeeded" for u in self.uploads
        ):
            for code in ("upload_check_failed", "upload_memory_failed"):
                if code in codes:
                    return "incomplete", code
            return "incomplete", "upload_failed"
        if self._processor_failed():
            return "incomplete", "processing_failed"
        return "complete", None

    def _processor_failed(self) -> bool:
        # Exports that can't be processed together are processed one by one instead
        retried = {
            w.get("processor")
            for w in self.warnings
            if w.get("code") == "consolidation_failed"
        }
        return any(
            p["status"] != "succeeded"
            and not (p["exports"] and p["processor"] in retried)
            for p in self.processors
        )
