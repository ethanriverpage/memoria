"""The site lists runs that were started on the command line."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from common.runs.events import NullEvents
from common.runs.options import RunOptions
from tests.helpers.cli_runs import run as run_memoria
from viewer.runs import command_line
from viewer.runs.command_line import recorded_events
from viewer.runs.manager import RunError
from viewer.runs.store import RunStore

from .conftest import wait_for, wait_until_over

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def used(folders):
    """The data folder of a site that was started before."""
    RunStore(folders.data / "runs.db").close()
    (folders.data / "runs").mkdir()
    return folders


def record(folders, name="a", status="succeeded", upload=False, warning=None, **options):
    """Do what a run on the command line does, and return its ID."""
    values = {"input_dir": str(folders.exports / name), "output": str(folders.output)}
    options = RunOptions(**{**values, "skip_upload": not upload, **options})
    with recorded_events(folders.data, options) as events:
        events.emit("run_started", mode="process", exports=[name])
        events.emit("processor_started", export=name, processor="P")
        files = {"succeeded": 2, "failed": 0, "total": 2}
        events.emit(
            "processor_finished", export=name, processor="P", status=status, files=files
        )
        if warning:
            events.emit("warning", code=warning, message="x")
        elif upload:
            events.emit("upload_started", album="x", processor="P", files=2)
            events.emit("upload_finished", album="x", processor="P", status="succeeded")
        if status:
            events.emit("run_finished", status=status, reason=None)
    return options.run_id


def test_listed_by_a_running_site(manager, folders):
    folders.export("a")
    id = record(folders)
    wait_for(lambda: manager.recent(1))
    run = manager.get(id)
    assert (run["state"], run["exports"]) == ("succeeded", ["a"])
    assert run["from_command_line"] and run["process"]
    assert run["output"] == str(folders.output)
    assert run["upload_result"] == "not_requested"
    assert run["progress"]["files"]["succeeded"] == 2
    assert run["created_at"] == run["started_at"] <= run["finished_at"]
    assert manager.last_runs()["a"]["id"] == id
    assert manager.events(id, 0, 100).finished
    assert not (folders.data / "runs" / id / command_line.RECORD_NAME).exists()


def test_listed_at_the_next_start(used, make_manager):
    ids = [record(used), record(used, "b", "failed")]
    manager = make_manager()
    wait_for(lambda: len(manager.recent(9)) == 2)
    assert manager.get(ids[1])["reason"] == "exports_failed"
    # And only once
    manager.stop()
    manager.start()
    manager.check()
    assert len(manager.recent(9)) == 2


def test_only_when_it_is_over(manager, folders):
    options = RunOptions(input_dir=str(folders.exports / "a"), skip_upload=True)
    with recorded_events(folders.data, options) as events:
        events.emit("run_started", exports=["a"])
        manager.check()
        assert manager.recent(9) == []
        # It doesn't hold up others either
        other = manager.create([folders.export("b")])
        assert wait_until_over(manager, other)["state"] == "succeeded"
        events.emit("run_finished", status="interrupted")
    wait_for(lambda: len(manager.recent(9)) == 2)
    run = manager.get(options.run_id)
    assert (run["state"], run["reason"]) == ("interrupted", "stopped_from_outside")
    assert run["output"] is None


@pytest.mark.skipif(sys.platform == "win32", reason="needs SIGKILL")
def test_killed(manager, folders):
    code = """
import sys, time
from pathlib import Path
from common.runs.options import RunOptions
from viewer.runs.command_line import recorded_events
options = RunOptions(input_dir=sys.argv[2])
with recorded_events(Path(sys.argv[1]), options) as events:
    events.emit("run_started", exports=["a"])
    print(options.run_id, flush=True)
    time.sleep(60)
"""
    process = subprocess.Popen(
        [sys.executable, "-c", code, str(folders.data), str(folders.exports / "a")],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        text=True,
    )
    id = process.stdout.readline().strip()
    manager.check()
    assert manager.recent(9) == []
    os.kill(process.pid, signal.SIGKILL)
    process.communicate()
    wait_for(lambda: manager.recent(9))
    run = manager.get(id)
    assert (run["state"], run["reason"]) == ("failed", "stopped_unexpectedly")


@pytest.mark.parametrize(
    "warning, upload, result",
    [
        (None, True, "complete"),
        ("immich_auth_failed", True, "not_attempted"),
        ("immich_not_configured", False, "not_requested"),
    ],
)
def test_upload(manager, folders, warning, upload, result):
    id = record(folders, upload=True, warning=warning)
    wait_for(lambda: manager.recent(1))
    run = manager.get(id)
    assert (run["upload"], run["upload_result"]) == (upload, result)
    # Others can use the same output, so nothing can be said about it
    assert (run["can_check"], run["check"], run["upload_again"]) == (None, None, None)
    assert (manager.problems(id), manager.overlay_cases(id)) == ([], [])


def test_no_check(manager, folders, monkeypatch):
    monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("IMMICH_API_KEY", "x")
    id = record(folders, upload=True)
    wait_for(lambda: manager.recent(1))
    with pytest.raises(RunError, match="command line") as error:
        manager.start_check(id)
    assert error.value.code == "COMMAND_LINE_RUN"
    with pytest.raises(RunError) as error:
        manager.clean_up_copies(id)
    assert error.value.code == "COMMAND_LINE_RUN"


def test_exports_elsewhere(used, make_manager, tmp_path):
    used.export("a")
    record(used, input_dir=str(tmp_path / "elsewhere/a"))
    manager = make_manager()
    wait_for(lambda: list((used.data / "runs").iterdir()) == [])
    assert manager.recent(9) == []


def test_several_exports(manager, folders):
    options = RunOptions(originals=str(folders.exports), skip_upload=True)
    with recorded_events(folders.data, options) as events:
        events.emit("run_started", exports=["a", "b"])
        events.emit("run_finished", status="succeeded")
    wait_for(lambda: manager.recent(1))
    assert set(manager.last_runs()) == {"a", "b"}


def test_path_only_with_a_password(folders, make_manager):
    manager = make_manager(show_names=False)
    id = record(folders)
    wait_for(lambda: manager.recent(1))
    assert manager.get(id)["output"] == "output"


def test_processed_files_are_linked(database, manager, folders, monkeypatch):
    added = []
    monkeypatch.setattr(manager._linker, "add", added.append)
    record(folders)
    wait_for(lambda: manager.recent(1))
    manager.link_outputs()
    assert added == [folders.output, folders.output]


class TestNotRecorded:
    def is_recorded(self, folders, **options):
        options = RunOptions(**{"input_dir": str(folders.exports / "a"), **options})
        with recorded_events(folders.data, options) as events:
            return not isinstance(events, NullEvents)

    def test_no_site(self, folders):
        assert not self.is_recorded(folders)
        assert list(folders.data.iterdir()) == []

    def test_only_a_part(self, used):
        assert self.is_recorded(used)
        assert not self.is_recorded(used, processor="P")
        assert not self.is_recorded(used, input_dir=None, upload_only="x")

    def test_started_by_another_program(self, used, monkeypatch):
        monkeypatch.setenv("MEMORIA_RUN_ID", "run_0123456789ab")
        assert not self.is_recorded(used)

    def test_unusable_folder(self, used):
        (used.data / "runs").rmdir()
        assert not self.is_recorded(used)


@pytest.mark.skipif(sys.platform == "win32", reason="has no permissions")
def test_private(used):
    folder = used.data / "runs" / record(used)
    assert folder.stat().st_mode & 0o77 == 0
    assert all(path.stat().st_mode & 0o77 == 0 for path in folder.iterdir())


def test_the_real_command_line(used, make_manager, tmp_path):
    used.export("a")
    arguments = (str(used.exports / "a"), "--data", str(used.data))
    code, events, _, output = run_memoria(tmp_path, *arguments)
    run_memoria(tmp_path, *arguments, "--no-record")
    folders = list((used.data / "runs").iterdir())
    assert [folder.name for folder in folders] == [events[0]["run_id"]], output
    lines = (folders[0] / "events.jsonl").read_text().splitlines()
    kinds = [event["type"] for event in events if event["run_id"] == folders[0].name]
    assert [json.loads(line)["type"] for line in lines] == kinds
    manager = make_manager()
    wait_for(lambda: manager.recent(1))
    assert (manager.recent(1)[0]["state"] == "succeeded") == (code == 0)
