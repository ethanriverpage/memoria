"""Checks from the page, whether the files of an output are in Immich."""

import os
import shutil
import signal

import pytest

from tests.viewer.runs.conftest import state_of, wait_for, wait_until_over, wait_until_working
from viewer.runs.manager import RunError
from viewer.runs.processes import find_processes


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("IMMICH_API_KEY", "x")


def check_of(manager, run):
    return manager.get(run["id"])["check"]


def wait_until_checked(manager, run):
    def is_over():
        check = check_of(manager, run)
        return check and check["state"] not in ("queued", "running") and check

    wait_for(is_over)
    return manager.get(run["id"])


def wait_until_checking(manager, run):
    wait_for(lambda: (check_of(manager, run) or {}).get("current"))


@pytest.fixture
def uploaded(manager, folders):
    """A run that uploaded, and was checked."""
    run = manager.create([folders.export("uploaded")], True)
    run = wait_until_checked(manager, run)
    assert run["check"]["status"] == "complete"
    return run


@pytest.fixture
def set_mode(folders, uploaded):
    return (folders.output / uploaded["output"] / "check-mode").write_text


def error_code(function, *args):
    with pytest.raises(RunError) as error:
        function(*args)
    return error.value.code


class TestWhen:
    def test_after_an_upload(self, uploaded):
        check = uploaded["check"]
        assert (uploaded["state"], check["state"]) == ("succeeded", "finished")
        assert check["counts"]["found"] == 3
        assert check["finished_at"] > uploaded["finished_at"]
        assert (uploaded["can_check"], uploaded["earlier_check"]) == ("available", None)
        assert uploaded["upload_again"] is None

    def test_after_an_upload_that_failed(self, manager, folders):
        run = manager.create([folders.export("a", "upload-fails")], True)
        assert wait_until_checked(manager, run)["upload_result"] == "incomplete"

    def test_after_uploading_again(self, manager, folders, set_mode, uploaded):
        set_mode("2")
        wait_until_checked(manager, manager.start_check(uploaded["id"]))
        again = manager.upload_again(uploaded["id"])
        set_mode("0")
        wait_until_over(manager, again)
        again = wait_until_checked(manager, again)
        # Both are about the same output
        assert again["check"] == check_of(manager, uploaded)
        assert again["check"]["status"] == "complete"
        assert manager.get(uploaded["id"])["upload_again"] is None

    def test_not_without_an_upload(self, manager, folders):
        run = wait_until_over(manager, manager.create([folders.export("a")]))
        assert (run["check"], run["can_check"]) == (None, None)
        assert error_code(manager.start_check, run["id"]) == "NOTHING_TO_CHECK"

    def test_not_after_cancelling_but_on_demand(self, manager, folders, set_mode, uploaded):
        output = folders.output / uploaded["output"]
        set_mode("1")
        wait_until_checked(manager, manager.start_check(uploaded["id"]))
        before = check_of(manager, uploaded)
        (output / "upload-mode").write_text("slow")
        again = manager.upload_again(uploaded["id"])
        wait_for(lambda: manager.get(again["id"])["progress"]["uploads"])
        assert error_code(manager.start_check, uploaded["id"]) == "ALREADY_UPLOADING"
        manager.cancel(again["id"])
        again = wait_until_over(manager, again)
        assert check_of(manager, again) == before
        # The cancelled upload doesn't prove that the file arrived
        assert manager.get(uploaded["id"])["upload_again"]["missing"] == 1
        assert manager.start_check(again["id"])["check"]["id"] != before["id"]

    def test_needs_immich(self, manager, uploaded, monkeypatch):
        monkeypatch.delenv("IMMICH_API_KEY")
        assert error_code(manager.start_check, uploaded["id"]) == "IMMICH_NOT_CONFIGURED"


class TestResults:
    def test_missing_files_can_be_uploaded_again(self, manager, set_mode, uploaded):
        set_mode("2")
        run = wait_until_checked(manager, manager.start_check(uploaded["id"]))
        assert run["check"]["status"] == "missing"
        assert run["check"]["counts"]["missing"] == 2
        # The run and its upload are as they were
        for key in ("state", "reason", "upload_result", "upload_reason", "finished_at"):
            assert run[key] == uploaded[key]
        assert run["upload_again"] == {
            "status": "available",
            "albums": ["iMessage/x"],
            "missing": 2,
        }
        assert manager.upload_again(run["id"])["upload_of"] == run["id"]

    def test_names_of_missing_files(self, manager, set_mode, uploaded):
        assert uploaded["check"]["has_files"]
        assert manager.check_files(uploaded["id"], "missing") == []
        set_mode("2")
        run = wait_until_checked(manager, manager.start_check(uploaded["id"]))
        names = [f"iMessage/x/messages/{i}.jpg" for i in range(2)]
        assert run["check"]["has_files"]
        assert manager.check_files(run["id"], "missing") == names
        assert manager.check_files(run["id"], "unreadable") == []
        # They stay as long as the numbers do
        set_mode("unavailable")
        run = wait_until_checked(manager, manager.start_check(uploaded["id"]))
        assert (run["check"]["has_files"], run["earlier_check"]["has_files"]) == (False, True)
        assert manager.check_files(run["id"], "missing") == names
        set_mode("1")
        wait_until_checked(manager, manager.start_check(uploaded["id"]))
        assert manager.check_files(run["id"], "missing") == names[:1]

    def test_no_answer_is_not_missing(self, manager, set_mode, uploaded):
        set_mode("unavailable")
        run = wait_until_checked(manager, manager.start_check(uploaded["id"]))
        check = run["check"]
        assert (check["state"], check["status"]) == ("finished", "unchecked")
        assert check["counts"] is None and "running" in check["message"]
        assert run["upload_again"] is None
        assert run["earlier_check"]["id"] == uploaded["check"]["id"]

    @pytest.mark.parametrize(
        "mode, state, reason",
        [
            ("crash", "interrupted", "stopped_unexpectedly"),
            ("no-events", "failed", "did_not_start"),
        ],
    )
    def test_crash(self, manager, set_mode, uploaded, mode, state, reason):
        set_mode(mode)
        check = wait_until_checked(manager, manager.start_check(uploaded["id"]))["check"]
        assert (check["state"], check["reason"]) == (state, reason)
        assert (check["status"], check["counts"]) == (None, None)
        assert check["message"]

    def test_output_is_gone(self, manager, folders, uploaded):
        shutil.rmtree(folders.output / uploaded["output"])
        assert manager.get(uploaded["id"])["can_check"] == "output_missing"
        assert error_code(manager.start_check, uploaded["id"]) == "OUTPUT_MISSING"
        # What was found before stays
        assert check_of(manager, uploaded) == uploaded["check"]

    def test_output_disappears_while_waiting(self, manager, folders, uploaded):
        first = manager.create([folders.export("a", "slow")])
        wait_until_working(manager, first)
        waiting = manager.start_check(uploaded["id"])["check"]
        assert waiting["state"] == "queued" and waiting["waits_for_run"]
        shutil.rmtree(folders.output / uploaded["output"])
        (folders.exports / "a/continue").touch()
        check = wait_until_checked(manager, uploaded)["check"]
        assert (check["state"], check["reason"]) == ("failed", "output_missing")
        assert not (folders.output / uploaded["output"]).exists()

    def test_leaves_no_files_behind(self, folders, uploaded):
        """The log can have names of files."""
        assert not list((folders.data / "runs").glob("check_*"))


class TestLists:
    """The list of runs and the exports page."""

    def missing(self, manager, run):
        """Return what the lists say, which has to be the same everywhere."""
        listed = {r["id"]: r for r in manager.recent(9)}[run["id"]]
        found = {
            (r["files_missing"], r["files_expected"])
            for r in (listed, manager.get(run["id"]))
        }
        (found,) = found
        return found

    def test_follows_the_same_rule_as_uploading_again(
        self, manager, set_mode, uploaded
    ):
        assert self.missing(manager, uploaded) == (0, 0)
        set_mode("2")
        assert manager.start_check(uploaded["id"])["is_checking"]
        wait_until_checked(manager, uploaded)
        assert self.missing(manager, uploaded) == (2, 3)
        last = manager.last_runs()["uploaded"]
        assert (last["files_missing"], last["is_checking"]) == (2, False)

        # Nothing new is known after a check without a result
        set_mode("unavailable")
        wait_until_checked(manager, manager.start_check(uploaded["id"]))
        assert self.missing(manager, uploaded) == (2, 3)

        # The upload is complete, but the check after it has no result either
        again = manager.upload_again(uploaded["id"])
        wait_until_over(manager, again)
        wait_until_checked(manager, again)
        assert self.missing(manager, uploaded) == (0, 0)
        assert self.missing(manager, again) == (0, 0)
        assert manager.get(uploaded["id"])["upload_again"] is None

    def test_still_missing_after_uploading_again(self, manager, set_mode, uploaded):
        set_mode("1")
        wait_until_checked(manager, manager.start_check(uploaded["id"]))
        again = manager.upload_again(uploaded["id"])
        wait_until_over(manager, again)
        wait_until_checked(manager, again)
        assert self.missing(manager, uploaded) == (1, 3)
        assert self.missing(manager, again) == (1, 3)

    def test_types_that_immich_does_not_take_are_not_expected(self, manager, uploaded):
        check = manager._db.last_check(uploaded["id"])
        counts = {**check.counts, "missing": 1, "found": 1, "unsupported": 1}
        manager._db.update_check(check.id, counts=counts)
        assert self.missing(manager, uploaded) == (1, 2)


class TestQueue:
    def test_one_at_a_time(self, manager, folders, set_mode, uploaded):
        """Runs and checks wait for each other. Checks are short, so they go first."""
        first = manager.create([folders.export("a", "slow")])
        second = manager.create([folders.export("b")])
        wait_until_working(manager, first)
        set_mode("slow")
        manager.start_check(uploaded["id"])
        assert error_code(manager.start_check, uploaded["id"]) == "ALREADY_CHECKING"
        assert check_of(manager, uploaded)["state"] == "queued"
        (folders.exports / "a/continue").touch()
        wait_until_checking(manager, uploaded)
        assert state_of(manager, first) == "succeeded"
        assert state_of(manager, second) == "queued"
        assert manager.get(second["id"])["waits_for_check"]
        (folders.output / uploaded["output"] / "continue").touch()
        second = wait_until_over(manager, second)
        assert second["started_at"] >= check_of(manager, uploaded)["finished_at"]


class TestCancel:
    def test_running(self, manager, folders, set_mode, uploaded, bystander):
        set_mode("slow")
        manager.start_check(uploaded["id"])
        wait_until_checking(manager, uploaded)
        assert manager.cancel_check(uploaded["id"])["check"]["cancelling"]
        run = wait_until_checked(manager, uploaded)
        assert run["check"]["state"] == "cancelled"
        assert (run["check"]["status"], run["check"]["counts"]) == (None, None)
        assert run["earlier_check"] == uploaded["check"]
        assert run["state"] == "succeeded"
        assert error_code(manager.cancel_check, uploaded["id"]) == "CHECK_IS_OVER"
        assert not find_processes(run["check"]["id"])
        assert bystander.poll() is None

    def test_waiting(self, manager, folders, uploaded):
        first = manager.create([folders.export("a", "slow")])
        wait_until_working(manager, first)
        manager.start_check(uploaded["id"])
        assert manager.cancel_check(uploaded["id"])["check"]["state"] == "cancelled"
        assert state_of(manager, first) == "running"

    def test_cancelling_a_run_leaves_the_check(self, manager, folders, set_mode, uploaded):
        set_mode("slow")
        manager.start_check(uploaded["id"])
        wait_until_checking(manager, uploaded)
        waiting = manager.create([folders.export("a")])
        assert manager.cancel(waiting["id"])["state"] == "cancelled"
        assert check_of(manager, uploaded)["state"] == "running"


class TestRestart:
    @pytest.fixture
    def checking(self, manager, set_mode, uploaded):
        set_mode("slow")
        manager.start_check(uploaded["id"])
        wait_until_checking(manager, uploaded)
        manager.stop()
        return uploaded

    def test_goes_on(self, make_manager, folders, checking):
        manager = make_manager()
        assert check_of(manager, checking)["state"] == "running"
        (folders.output / checking["output"] / "continue").touch()
        check = wait_until_checked(manager, checking)["check"]
        assert (check["state"], check["status"]) == ("finished", "complete")

    def test_finished_meanwhile(self, make_manager, folders, checking):
        (folders.output / checking["output"] / "continue").touch()
        (path,) = (folders.data / "runs").glob("check_*")
        wait_for(lambda: not find_processes(path.name))
        check = wait_until_checked(make_manager(), checking)["check"]
        assert (check["state"], check["status"]) == ("finished", "complete")

    def test_killed_meanwhile(self, make_manager, folders, checking):
        (path,) = (folders.data / "runs").glob("check_*")
        for process in find_processes(path.name):
            os.kill(process.pid, signal.SIGKILL)
        wait_for(lambda: not find_processes(path.name))
        run = wait_until_checked(make_manager(), checking)
        assert (run["check"]["state"], run["check"]["reason"]) == (
            "interrupted",
            "site_was_stopped",
        )
        assert run["check"]["status"] is None
        assert run["earlier_check"] == checking["check"]


def test_api(manager, uploaded, set_mode):
    """Only counts and reasons, no paths or names of files."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from viewer.api.routes import runs

    app = FastAPI()
    app.include_router(runs.router)
    app.add_exception_handler(RunError, runs.handle_run_error)
    app.state.runs = manager
    client = TestClient(app)
    path = f"/api/runs/{uploaded['id']}/check"
    set_mode("slow")
    assert client.post(path).status_code == 201
    assert client.post(path).json()["detail"]["error"]["code"] == "ALREADY_CHECKING"
    wait_until_checking(manager, uploaded)
    assert client.post(f"{path}/cancel").json()["check"]["cancelling"]
    wait_until_checked(manager, uploaded)
    set_mode("2")
    assert client.post(path).status_code == 201
    wait_until_checked(manager, uploaded)
    answer = client.get(f"/api/runs/{uploaded['id']}")
    assert answer.json()["check"]["counts"]["missing"] == 2
    assert ".jpg" not in answer.text and str(manager._output) not in answer.text
    answer = client.get(f"{path}/files", params={"kind": "missing", "limit": 1}).json()
    assert answer == {"total": 2, "files": ["iMessage/x/messages/0.jpg"]}
    assert client.get(f"{path}/files", params={"kind": "found"}).status_code == 422
