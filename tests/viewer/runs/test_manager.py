"""The queue, cancelling, crashes and restarts."""

import os
import shutil
import signal
import stat
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from viewer.runs.manager import DataFolderInUse, RunError
from viewer.runs.processes import find_processes
from viewer.runs.store import RunStore

from .conftest import state_of, wait_for, wait_until_over, wait_until_working


class TestQueue:
    def test_one_at_a_time_in_order(self, manager, folders):
        first = manager.create([folders.export("a", "slow")])
        second = manager.create([folders.export("b")])
        third = manager.create([folders.export("c")])
        wait_until_working(manager, first)
        assert [manager.get(r["id"])["runs_ahead"] for r in (second, third)] == [1, 2]
        assert (state_of(manager, second), state_of(manager, third)) == (
            "queued",
            "queued",
        )
        (folders.exports / "a/continue").touch()
        runs = [wait_until_over(manager, r) for r in (first, second, third)]
        assert [r["state"] for r in runs] == ["succeeded"] * 3
        assert runs[0]["finished_at"] <= runs[1]["started_at"]
        assert runs[1]["finished_at"] <= runs[2]["started_at"]
        assert [r["id"] for r in manager.recent(2)] == [third["id"], second["id"]]
        assert [r["id"] for r in manager.recent(9, second["id"])] == [first["id"]]

    def test_every_run_has_its_own_output(self, manager, folders):
        name = folders.export("a")
        runs = [wait_until_over(manager, manager.create([name])) for _ in range(2)]
        assert runs[0]["output"] != runs[1]["output"]
        assert not runs[0]["output_is_partial"]
        for run in runs:
            assert (folders.output / run["output"] / "file.jpg").exists()

    def test_several_exports(self, manager, folders):
        run = manager.create([folders.export("a"), folders.export("b"), "a"])
        assert run["exports"] == ["a", "b"]
        assert wait_until_over(manager, run)["state"] == "succeeded"
        chosen = folders.data / "runs" / run["id"] / "exports"
        assert sorted(p.name for p in chosen.iterdir()) == ["a", "b"]
        assert set(manager.last_runs()) == {"a", "b"}

    def test_export_that_disappears_while_waiting(self, manager, folders):
        first = manager.create([folders.export("a", "slow")])
        second = manager.create([folders.export("b")])
        (folders.exports / "b").rename(folders.exports / "moved")
        (folders.exports / "a/continue").touch()
        wait_until_over(manager, first)
        run = wait_until_over(manager, second)
        assert (run["state"], run["reason"]) == ("failed", "export_unavailable")
        assert run["output"] is None

    def test_output_folder_is_missing(self, manager, folders):
        folders.output.rmdir()
        run = wait_until_over(manager, manager.create([folders.export("a")]))
        assert (run["state"], run["reason"]) == ("failed", "output_not_writable")
        assert run["message"]


class TestSpace:
    @pytest.fixture
    def set_free(self, monkeypatch):
        def set_free(bytes):
            usage = SimpleNamespace(free=bytes)
            monkeypatch.setattr(shutil, "disk_usage", lambda path: usage)

        return set_free

    def export(self, folders, name, size):
        folders.export(name)
        (folders.exports / name / "sub").mkdir()
        (folders.exports / name / "sub/video.mp4").write_bytes(b"x" * size)
        return name

    def test_too_large(self, manager, folders, set_free):
        set_free(1000)
        run = manager.create([self.export(folders, "a", 1000)])  # And the mode file
        run = wait_until_over(manager, run)
        assert (run["state"], run["reason"]) == ("failed", "not_enough_space")
        assert "free space" in run["message"]
        assert not run["output_is_partial"]
        assert list(folders.output.iterdir()) == []

    def test_all_exports_of_a_run_count(self, manager, folders, set_free):
        set_free(1000)
        names = [self.export(folders, name, 600) for name in "ab"]
        both = wait_until_over(manager, manager.create(names))
        one = wait_until_over(manager, manager.create(names[:1]))
        assert (both["reason"], one["state"]) == ("not_enough_space", "succeeded")

    def test_zips_need_space_to_be_unpacked(
        self, manager, folders, set_free, monkeypatch
    ):
        monkeypatch.setattr(manager.exports, "unpacked_size", lambda path: 600)
        set_free(1000)
        run = manager.create([self.export(folders, "a", 600)])
        assert wait_until_over(manager, run)["reason"] == "not_enough_space"

    def test_checked_when_it_starts(self, manager, folders, set_free):
        first = manager.create([folders.export("a", "slow")])
        second = manager.create([self.export(folders, "b", 1000)])
        third = manager.create([self.export(folders, "c", 10)])
        set_free(100)
        (folders.exports / "a/continue").touch()
        assert wait_until_over(manager, first)["state"] == "succeeded"
        assert wait_until_over(manager, second)["reason"] == "not_enough_space"
        assert wait_until_over(manager, third)["state"] == "succeeded"

    def test_can_be_cancelled_meanwhile(self, manager, folders, monkeypatch):
        looking, go_on = threading.Event(), threading.Event()

        def size(path):
            looking.set()
            assert go_on.wait(10)
            return 1

        monkeypatch.setattr(manager.exports, "size", size)
        run = manager.create([folders.export("a")])
        assert looking.wait(10)
        assert manager.cancel(run["id"])["state"] == "cancelled"
        go_on.set()
        after = wait_until_over(manager, manager.create([folders.export("b")]))
        assert after["state"] == "succeeded"
        assert manager.get(run["id"])["started_at"] is None

    def test_unknown_space(self, manager, folders, monkeypatch):
        def fail(path):
            raise OSError

        monkeypatch.setattr(shutil, "disk_usage", fail)
        run = wait_until_over(manager, manager.create([folders.export("a")]))
        assert run["state"] == "succeeded"
        assert manager.free_space() is None


class TestEnd:
    @pytest.mark.parametrize(
        ("mode", "state", "reason"),
        [
            ("fails", "failed", "exports_failed"),
            ("no-events", "failed", "did_not_start"),
            ("crash", "failed", "stopped_unexpectedly"),
        ],
    )
    def test_failures(self, manager, folders, mode, state, reason):
        run = wait_until_over(manager, manager.create([folders.export("a", mode)]))
        assert (run["state"], run["reason"]) == (state, reason)
        assert run["message"]
        assert run["output_is_partial"]
        assert "running" not in {p["status"] for p in run["progress"]["processors"]}

    def test_upload_is_judged_separately(self, manager, folders, monkeypatch):
        monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://127.0.0.1:9")
        monkeypatch.setenv("IMMICH_API_KEY", "k")
        for mode, upload, result in (
            ("ok", False, "not_requested"),
            ("ok", True, "complete"),
            ("upload-fails", True, "incomplete"),
            ("no-events", True, "not_attempted"),
        ):
            name = folders.export(f"{mode}-{upload}", mode)
            run = manager.create([name], upload)
            assert run["upload_result"] is None
            run = wait_until_over(manager, run)
            assert run["upload_result"] == result
            if mode == "upload-fails":  # The exit code is 0
                assert run["state"] == "succeeded"

    def test_files_that_were_set_aside(self, make_manager, folders):
        manager = make_manager()
        plain = wait_until_over(manager, manager.create([folders.export("a")]))
        run = manager.create([folders.export("b", "set-aside")])
        run = wait_until_over(manager, run)
        assert (run["state"], run["files_set_aside"]) == ("succeeded", 1)
        assert run["progress"]["files"]["set_aside"] == 1
        assert run["progress"]["processors"][0]["files"]["set_aside"] == 1
        assert plain["files_set_aside"] == 0

        # Runs from before this was stored are counted at the start
        for item in (plain, run):
            progress = item["progress"]
            del progress["files"]["set_aside"]
            manager._db.update(item["id"], progress=progress)
        assert manager.last_runs()["b"]["files_set_aside"] == 0
        manager.stop()
        manager = make_manager()
        wait_for(lambda: manager.last_runs()["b"]["files_set_aside"] == 1)
        assert manager._db.without_set_aside() == []

    def test_events_of_others_and_late_events_are_ignored(self, manager, folders):
        run = manager.create([folders.export("a", "foreign")])
        run = wait_until_over(manager, run)
        assert run["state"] == "succeeded"
        assert run["progress"]["warnings"] == []
        page = manager.events(run["id"], 0, 100)
        assert {e["run_id"] for e in page.events} == {run["id"]}
        assert page.events[-1]["type"] == "run_finished"
        assert page.finished
        later = manager.events(run["id"], page.next, 100)
        assert (later.events, later.finished) == ([], True)

    def test_event_pages(self, manager, folders):
        run = wait_until_over(manager, manager.create([folders.export("a")]))
        everything = manager.events(run["id"], 0, 100).events
        position, events = 0, []
        for _ in everything:
            page = manager.events(run["id"], position, 1)
            events += page.events
            position = page.next
        assert events == everything
        assert page.finished


class TestUploadAgain:
    @pytest.fixture
    def failed(self, manager, folders, monkeypatch):
        """A run that was processed but not uploaded."""
        monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://127.0.0.1:9")
        monkeypatch.setenv("IMMICH_API_KEY", "k")
        run = manager.create([folders.export("a", "upload-fails")], True)
        return wait_until_over(manager, run)

    def test_uses_the_same_output(self, manager, folders, failed, monkeypatch):
        assert failed["upload_again"] == {
            "status": "available",
            "albums": ["iMessage/x"],
            "missing": 0,
        }
        # Neither the export nor more space are needed
        shutil.rmtree(folders.exports / "a")
        monkeypatch.setattr(manager, "free_space", lambda: 0)
        run = manager.upload_again(failed["id"])
        assert (run["upload_of"], run["exports"]) == (failed["id"], ["a"])
        run = wait_until_over(manager, run)
        assert (run["state"], run["upload_result"]) == ("succeeded", "complete")
        assert (run["output"], run["upload_again"]) == (failed["output"], None)
        assert [p.name for p in folders.output.iterdir()] == [failed["output"]]
        original = manager.get(failed["id"])
        assert original["later_upload"]["id"] == run["id"]
        assert original["upload_result"] == "incomplete"  # What happened then
        assert run["later_upload"] is None

    def test_can_fail_again(self, manager, folders, failed):
        mode = folders.output / failed["output"] / "upload-mode"
        mode.write_text("fails")
        second = wait_until_over(manager, manager.upload_again(failed["id"]))
        assert (second["state"], second["reason"]) == ("failed", "upload_failed")
        assert second["upload_result"] == "incomplete"
        assert not second["output_is_partial"]
        mode.unlink()
        third = wait_until_over(manager, manager.upload_again(second["id"]))
        assert (third["state"], third["upload_of"]) == ("succeeded", failed["id"])

    def test_one_at_a_time_and_cancel(self, manager, folders, failed):
        (folders.output / failed["output"] / "upload-mode").write_text("slow")
        run = manager.upload_again(failed["id"])
        wait_for(lambda: manager.get(run["id"])["progress"]["uploads"])
        with pytest.raises(RunError) as error:
            manager.upload_again(failed["id"])
        assert error.value.code == "ALREADY_UPLOADING"
        manager.cancel(run["id"])
        run = wait_until_over(manager, run)
        assert (run["state"], run["upload_result"]) == ("cancelled", "incomplete")
        assert run["upload_again"]["status"] == "available"
        assert not run["output_is_partial"]

    @pytest.mark.parametrize("emptied", [True, False])
    def test_output_is_gone(self, manager, folders, failed, emptied):
        first = manager.create([folders.export("b", "slow")])
        waiting = manager.upload_again(failed["id"])
        output = folders.output / failed["output"]
        shutil.rmtree(output)
        if emptied:
            output.mkdir()
        (folders.exports / "b/continue").touch()
        wait_until_over(manager, first)
        run = wait_until_over(manager, waiting)
        assert (run["state"], run["reason"]) == ("failed", "output_missing")
        assert "again" in run["message"]
        assert output.exists() == emptied  # It isn't made again
        assert manager.get(failed["id"])["upload_again"]["status"] == "output_missing"
        with pytest.raises(RunError) as error:
            manager.upload_again(failed["id"])
        assert error.value.code == "OUTPUT_MISSING"

    def test_only_after_processing_without_upload(self, manager, folders, failed):
        cancelled = manager.create([folders.export("slow", "slow")], True)
        wait_until_working(manager, cancelled)
        manager.cancel(cancelled["id"])
        for run in (
            cancelled,
            manager.create([folders.export("local")]),
            manager.create([folders.export("fine")], True),
            manager.create([folders.export("fails", "fails")], True),
        ):
            assert wait_until_over(manager, run)["upload_again"] is None
            with pytest.raises(RunError) as error:
                manager.upload_again(run["id"])
            assert error.value.code == "NOTHING_TO_UPLOAD_AGAIN"

    def test_not_for_exports_that_were_processed_together(
        self, manager, folders, failed
    ):
        """--upload-only would leave their files out and still succeed."""
        (folders.output / failed["output"] / "imessage_consolidated").mkdir()
        assert manager.get(failed["id"])["upload_again"] is None
        with pytest.raises(RunError):
            manager.upload_again(failed["id"])

    def test_needs_immich(self, manager, failed, monkeypatch):
        monkeypatch.delenv("IMMICH_API_KEY")
        with pytest.raises(RunError) as error:
            manager.upload_again(failed["id"])
        assert error.value.code == "IMMICH_NOT_CONFIGURED"

    def test_database_from_before(self, manager, make_manager, folders, failed):
        manager._db._db.execute("ALTER TABLE runs DROP COLUMN upload_of")
        manager.stop()
        manager = make_manager()
        run = wait_until_over(manager, manager.upload_again(failed["id"]))
        assert run["upload_of"] == failed["id"]


class TestCancel:
    def test_waiting_run(self, manager, folders):
        first = manager.create([folders.export("a", "slow")])
        second = manager.create([folders.export("b")])
        wait_until_working(manager, first)
        assert manager.cancel(second["id"])["state"] == "cancelled"
        assert state_of(manager, first) == "running"
        (folders.exports / "a/continue").touch()
        assert wait_until_over(manager, first)["state"] == "succeeded"
        assert not (folders.data / "runs" / second["id"]).exists()

    @pytest.mark.parametrize("mode", ["slow", "stubborn"])
    def test_keeps_partial_output(self, manager, folders, mode):
        run = manager.create([folders.export("a", mode)])
        wait_until_working(manager, run)
        assert manager.cancel(run["id"])["cancelling"]
        manager.cancel(run["id"])  # Asking again changes nothing
        run = wait_until_over(manager, run)
        # The exit code of the slow one is 0
        assert (run["state"], run["output_is_partial"]) == ("cancelled", True)
        assert not run["cancelling"]
        assert (folders.output / run["output"] / "file.jpg").exists()
        with pytest.raises(RunError) as error:
            manager.cancel(run["id"])
        assert error.value.code == "RUN_IS_OVER"

    @pytest.mark.parametrize("mode", ["workers", "workers-stubborn"])
    def test_stops_the_workers_first(self, manager, folders, bystander, mode):
        run = manager.create([folders.export("a", mode)])
        wait_for(lambda: len(find_processes(run["id"])) == 3)
        manager.cancel(run["id"])
        run = wait_until_over(manager, run)
        assert run["state"] == "cancelled"
        assert find_processes(run["id"]) == []
        assert bystander.poll() is None

    def test_next_run_waits_for_the_workers(self, manager, folders):
        run = manager.create([folders.export("a", "workers-stubborn")])
        following = manager.create([folders.export("b")])
        wait_for(lambda: len(find_processes(run["id"])) == 3)
        manager.cancel(run["id"])

        def check():
            started = manager.get(following["id"])["started_at"]
            if started:
                assert find_processes(run["id"]) == []
            return started

        wait_for(check)


class TestCrash:
    @pytest.mark.parametrize("mode", ["workers-orphans", "workers-orphans-stubborn"])
    def test_not_over_until_the_workers_are_gone(self, manager, folders, mode):
        run = manager.create([folders.export("a", mode)])
        run = wait_until_over(manager, run)
        assert (run["state"], run["reason"]) == ("failed", "stopped_unexpectedly")
        assert find_processes(run["id"]) == []
        events = folders.data / "runs" / run["id"] / "events.jsonl"
        size = events.stat().st_size
        time.sleep(0.3)
        assert events.stat().st_size == size


class TestRestart:
    def test_reconnects_to_a_live_run(self, make_manager, folders):
        before = make_manager()
        run = before.create([folders.export("a", "slow")])
        waiting = before.create([folders.export("b")])
        wait_until_working(before, run)
        before.stop()
        assert find_processes(run["id"])

        after = make_manager()
        time.sleep(0.3)
        assert state_of(after, run) == "running"
        (folders.exports / "a/continue").touch()
        assert wait_until_over(after, run)["state"] == "succeeded"
        assert wait_until_over(after, waiting)["state"] == "succeeded"

    def test_can_cancel_after_a_restart(self, make_manager, folders):
        before = make_manager()
        run = before.create([folders.export("a", "workers-stubborn")])
        wait_for(lambda: len(find_processes(run["id"])) == 3)
        before.stop()
        after = make_manager()
        after.cancel(run["id"])
        assert wait_until_over(after, run)["state"] == "cancelled"
        assert find_processes(run["id"]) == []

    def test_cancelling_continues_after_a_restart(self, make_manager, folders):
        before = make_manager(stop_seconds=60)
        run = before.create([folders.export("a", "stubborn")])
        wait_until_working(before, run)
        before.cancel(run["id"])
        before.stop()
        after = make_manager()
        assert wait_until_over(after, run)["state"] == "cancelled"

    def test_run_died_meanwhile(self, make_manager, folders):
        before = make_manager()
        run = before.create([folders.export("a", "slow")])
        wait_until_working(before, run)
        before.stop()
        (process,) = find_processes(run["id"])
        os.kill(process.pid, signal.SIGKILL)
        run = wait_until_over(make_manager(), run)
        assert (run["state"], run["reason"]) == ("interrupted", "site_was_stopped")
        assert run["output_is_partial"]

    def test_only_the_workers_are_left(self, make_manager, folders):
        before = make_manager()
        run = before.create([folders.export("a", "workers")])
        wait_for(lambda: len(find_processes(run["id"])) == 3)
        before.stop()
        (parent,) = {p.group for p in find_processes(run["id"])}
        os.kill(parent, signal.SIGKILL)
        assert wait_for(lambda: len(find_processes(run["id"])) == 2)
        run = wait_until_over(make_manager(), run)
        assert run["state"] == "interrupted"
        assert find_processes(run["id"]) == []

    def test_run_finished_meanwhile(self, make_manager, folders):
        before = make_manager()
        run = before.create([folders.export("a", "slow")])
        wait_until_working(before, run)
        before.stop()
        (folders.exports / "a/continue").touch()
        wait_for(lambda: not find_processes(run["id"]))
        assert wait_until_over(make_manager(), run)["state"] == "succeeded"

    def test_reused_process_id(self, make_manager, folders, bystander):
        make_manager().stop()
        store = RunStore(folders.data / "runs.db")
        store.add("run_0123456789ab", ["a"], False, "out")
        # An unrelated process now has the ID, and is the leader of its own group
        store.update(
            "run_0123456789ab",
            state="running",
            started_at="2026-01-01T00:00:00+00:00",
            pid=bystander.pid,
            cancel_requested_at=None,
        )
        store.close()
        manager = make_manager()
        run = wait_until_over(manager, {"id": "run_0123456789ab"})
        assert run["state"] == "interrupted"
        time.sleep(0.2)
        assert bystander.poll() is None

    def test_site_stopped_right_after_starting_a_run(self, make_manager, folders):
        before = make_manager()
        run = before.create([folders.export("a", "slow")])
        wait_until_working(before, run)
        before._db.update(run["id"], pid=None)
        before.stop()
        after = make_manager()
        time.sleep(0.2)
        assert state_of(after, run) == "running"
        after.cancel(run["id"])
        assert wait_until_over(after, run)["state"] == "cancelled"

    def test_second_site_with_the_same_data(self, manager, make_manager):
        with pytest.raises(DataFolderInUse):
            make_manager()


def test_unknown_processes_change_nothing(make_manager, folders, monkeypatch):
    before = make_manager()
    run = before.create([folders.export("a", "slow")])
    wait_until_working(before, run)
    before.stop()

    def fail(*args, **kwargs):
        raise OSError

    with monkeypatch.context() as patch:
        patch.setattr("viewer.runs.processes.subprocess.run", fail)
        patch.setattr("viewer.runs.processes.sys.platform", "darwin")
        after = make_manager()
        time.sleep(0.3)
        assert state_of(after, run) == "running"
    (folders.exports / "a/continue").touch()
    assert wait_until_over(after, run)["state"] == "succeeded"


def test_files_are_private(manager, folders):
    run = wait_until_over(manager, manager.create([folders.export("a")]))
    paths = [folders.data / "runs", folders.data / "runs" / run["id"]]
    assert {stat.S_IMODE(p.stat().st_mode) for p in paths} == {0o700}
    files = [folders.data / "runs.db", paths[1] / "events.jsonl"]
    assert {stat.S_IMODE(p.stat().st_mode) for p in files} == {0o600}


def test_find_processes_ignores_zombies():
    process = subprocess.Popen(
        ["true"], env={**os.environ, "MEMORIA_RUN_ID": "run_00000000dead"}
    )
    time.sleep(0.3)
    assert find_processes("run_00000000dead") == []
    process.wait()
