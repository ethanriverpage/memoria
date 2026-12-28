"""Tests for the events of a run."""

import json
import os
import pickle
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import pytest

from common.output.activity import current_listener, listening
from common.output.progress import (
    chunked_progress,
    progress_bar,
    streaming_progress,
)
from common.output.summary import print_processing_summary
from common.processing import process_batches_threaded
from common.runs import JsonlEvents, NullEvents, RunOptions, execute_run, new_run_id
from common.runs import uploads
from common.runs.events import (
    PROGRESS_INTERVAL,
    WARNINGS,
    ProcessorEvents,
    report_activity,
)
from common.runs.uploads import Uploader


def read_events(path: Path) -> list:
    return [json.loads(line) for line in path.read_text().splitlines()]


class ListEvents:
    """Keeps events in memory."""

    enabled = True

    def __init__(self):
        self.events = []

    def emit(self, type, **fields):
        self.events.append({"type": type, "at": time.monotonic(), **fields})


class Recorder:
    def __init__(self):
        self.calls = []

    def on_progress(self, *args):
        self.calls.append(args)

    def on_summary(self, *args):
        self.calls.append(args)


def _emit_many(events, worker: int, count: int) -> None:
    for i in range(count):
        events.emit("progress", worker=worker, i=i, filler="x" * 3000)


class TestJsonlEvents:
    def test_every_event_has_the_common_fields(self, tmp_path):
        path = tmp_path / "events.jsonl"
        JsonlEvents(path, "run_1").emit("run_started", exports=["a"])
        (event,) = read_events(path)
        assert event["v"] == 1
        assert event["run_id"] == "run_1"
        assert event["type"] == "run_started"
        assert event["time"].endswith("+00:00")

    def test_appends_to_an_existing_file(self, tmp_path):
        path = tmp_path / "events.jsonl"
        for run_id in ("run_1", "run_2"):
            JsonlEvents(path, run_id).emit("run_started")
        assert [e["run_id"] for e in read_events(path)] == ["run_1", "run_2"]

    def test_line_breaks_stay_inside_one_line(self, tmp_path):
        path = tmp_path / "events.jsonl"
        JsonlEvents(path, "run_1").emit("export_started", export="a\nb\u2028c")
        assert len(path.read_bytes().splitlines()) == 1
        assert read_events(path)[0]["export"] == "a\nb\u2028c"

    def test_lines_from_processes_and_threads_do_not_mix(self, tmp_path):
        path = tmp_path / "events.jsonl"
        events = JsonlEvents(path, "run_1")
        with ProcessPoolExecutor(4) as processes, ThreadPoolExecutor(4) as threads:
            jobs = [processes.submit(_emit_many, events, n, 200) for n in range(4)]
            jobs += [threads.submit(_emit_many, events, n, 200) for n in range(4, 8)]
            for job in jobs:
                job.result()
        written = read_events(path)
        assert len(written) == 8 * 200
        for worker in range(8):
            order = [e["i"] for e in written if e["worker"] == worker]
            assert order == list(range(200))

    def test_failure_is_reported_once_and_not_raised(self, tmp_path, caplog):
        events = JsonlEvents(tmp_path / "missing" / "events.jsonl", "run_1")
        events.emit("run_started")
        events.emit("run_finished")
        assert len(caplog.records) == 1
        assert "The run continues" in caplog.text

    def test_unserializable_field_is_not_raised(self, tmp_path):
        JsonlEvents(tmp_path / "e", "run_1").emit("run_started", x=object())

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
    def test_pipe_without_a_reader_does_not_block(self, tmp_path):
        os.mkfifo(tmp_path / "pipe")
        JsonlEvents(tmp_path / "pipe", "run_1").emit("run_started")

    def test_is_picklable(self, tmp_path):
        events = pickle.loads(pickle.dumps(JsonlEvents(tmp_path / "e", "run_1")))
        events.emit("run_started")
        assert len(read_events(tmp_path / "e")) == 1


class TestActivity:
    def test_no_listener_by_default(self):
        assert current_listener() is None
        assert list(progress_bar([1, 2], "Process", "Copying")) == [1, 2]

    def test_progress_bars_report(self):
        recorder = Recorder()
        with listening(recorder):
            list(progress_bar(["a", "b"], "Process", "Copying"))
            list(streaming_progress(iter("ab"), "Preprocess", "Scanning"))
            list(chunked_progress(list("abcde"), 2, "EXIF", "Writing"))
        assert recorder.calls == [
            ("Process", "Copying", 0, 2),
            ("Process", "Copying", 1, 2),
            ("Process", "Copying", 2, 2),
            ("Preprocess", "Scanning", 0, None),
            ("Preprocess", "Scanning", 1, None),
            ("Preprocess", "Scanning", 2, None),
            ("EXIF", "Writing", 0, 5),
            ("EXIF", "Writing", 2, 5),
            ("EXIF", "Writing", 4, 5),
            ("EXIF", "Writing", 5, 5),
        ]
        assert current_listener() is None

    @pytest.mark.parametrize("threads", [1, 2])
    def test_batches_report_items(self, threads):
        recorder = Recorder()
        with listening(recorder):
            process_batches_threaded(list(range(250)), list, threads, batch_size=100)
        assert recorder.calls[0][2:] == (0, 250)
        assert recorder.calls[-1][2:] == (250, 250)


class TestActivityReporter:
    def test_progress_is_limited_but_ends_at_the_latest_value(self):
        events = ListEvents()
        started = time.monotonic()
        with report_activity(events, processor="X"):
            for _ in progress_bar(range(120), "Process", "Copying"):
                time.sleep(0.01)
        elapsed = time.monotonic() - started
        assert 2 <= len(events.events) <= elapsed / PROGRESS_INTERVAL + 2
        assert events.events[-1]["done"] == 120
        assert events.events[-1]["processor"] == "X"
        assert events.events[-1]["step"] == "process"
        gaps = [
            b["at"] - a["at"] for a, b in zip(events.events, events.events[1:-1])
        ]
        assert all(gap >= PROGRESS_INTERVAL * 0.9 for gap in gaps)

    def test_latest_value_follows_during_a_quiet_step(self):
        events = ListEvents()
        with report_activity(events):
            list(progress_bar(range(5), "Process", "Copying"))
            time.sleep(PROGRESS_INTERVAL * 1.5)
            assert [e["done"] for e in events.events] == [0, 5]
        assert len(events.events) == 2

    def test_nothing_is_tracked_without_events(self):
        with report_activity(NullEvents()):
            assert current_listener() is None

    def test_files_are_added_up(self):
        events = ListEvents()
        processor = ProcessorEvents(events, "iMessage", "imessage-mac-20250101")
        processor.start()
        with processor.activity():
            print_processing_summary(3, 1, 4, "out")
            print_processing_summary(2, 0, 2, "out")
        processor.finish("succeeded")
        processor.finish("failed")  # ignored
        assert [e["type"] for e in events.events] == [
            "processor_started",
            "processor_finished",
        ]
        assert events.events[-1]["status"] == "succeeded"
        assert events.events[-1]["files"] == {"succeeded": 5, "failed": 1, "total": 6}


class TestUploader:
    @pytest.mark.parametrize("rc, status", [(0, "succeeded"), (3, "failed")])
    def test_reports_result(self, tmp_path, monkeypatch, rc, status):
        monkeypatch.setattr(uploads, "immich_upload", lambda **kwargs: rc)
        (tmp_path / "a.jpg").write_bytes(b"x")
        (tmp_path / "issues").mkdir()
        (tmp_path / "issues/b.jpg").write_bytes(b"x")
        events = ListEvents()
        uploader = Uploader(events)
        assert (
            uploader.upload(path=str(tmp_path), album="Google/a", url="u", key="SECRET")
            == rc
        )
        started, finished = events.events
        assert started["files"] == 1
        assert finished["status"] == status
        assert (uploader.succeeded, uploader.failed) == ((1, 0) if rc == 0 else (0, 1))
        assert "SECRET" not in repr(events.events)

    def test_exception_counts_as_failed(self, tmp_path, monkeypatch):
        def broken(**kwargs):
            raise FileNotFoundError("private.jpg")

        monkeypatch.setattr(uploads, "immich_upload", broken)
        events = ListEvents()
        uploader = Uploader(events)
        with pytest.raises(FileNotFoundError):
            uploader.upload(path=str(tmp_path), album="Google/a")
        assert uploader.failed == 1
        assert events.events[-1]["status"] == "failed"
        assert "private" not in repr(events.events)


class TestExecuteRun:
    def test_missing_input(self, tmp_path):
        events = ListEvents()
        result = execute_run(
            RunOptions(input_dir=str(tmp_path / "gone"), skip_upload=True), events
        )
        assert not result.ok
        assert result.reason == "input_not_found"
        assert [e["type"] for e in events.events] == ["run_started", "run_finished"]
        assert events.events[-1]["status"] == "failed"

    def test_unknown_processor(self, tmp_path):
        result = execute_run(
            RunOptions(input_dir=str(tmp_path), processor="nope", skip_upload=True)
        )
        assert result.reason == "unknown_processor"

    def test_unrecognized_export(self, tmp_path):
        events = ListEvents()
        result = execute_run(
            RunOptions(input_dir=str(tmp_path), skip_upload=True), events
        )
        assert (result.succeeded, result.failed, result.ok) == (0, 1, False)
        warnings = [e["code"] for e in events.events if e["type"] == "warning"]
        assert warnings == ["no_processor_matched"]

    @pytest.mark.parametrize(
        "error, status", [(KeyboardInterrupt, "interrupted"), (RuntimeError, "failed")]
    )
    def test_run_always_finishes(self, tmp_path, monkeypatch, error, status):
        def broken(*args):
            raise error("/private/photo.jpg")

        monkeypatch.setattr("common.runs.runner._run", broken)
        events = ListEvents()
        with pytest.raises(error):
            execute_run(RunOptions(input_dir=str(tmp_path), skip_upload=True), events)
        assert events.events[-1]["type"] == "run_finished"
        assert events.events[-1]["status"] == status
        assert "private" not in repr(events.events)

    def test_key_is_not_in_the_repr(self):
        assert "SECRET" not in repr(RunOptions(immich_key="SECRET"))


def test_run_id_can_be_chosen(monkeypatch):
    monkeypatch.setenv("MEMORIA_RUN_ID", "run_0123456789ab")
    assert new_run_id() == "run_0123456789ab"
    for value in ("", "run_1", "../x", "run_0123456789ab\n"):
        monkeypatch.setenv("MEMORIA_RUN_ID", value)
        assert new_run_id() != value


def test_cli_does_not_need_the_viewer_packages():
    """memoria.py must load without the packages of requirements-viewer.txt."""
    root = Path(__file__).resolve().parents[2]
    code = (
        "import sys\n"
        "for name in ('fastapi', 'starlette', 'uvicorn', 'viewer'):\n"
        "    sys.modules[name] = None\n"
        "import memoria\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=root, check=True)


def test_docs_list_every_warning():
    docs = Path(__file__).resolve().parents[2] / "docs/Run-Events.md"
    text = docs.read_text()
    assert [code for code in WARNINGS if f"`{code}`" not in text] == []
