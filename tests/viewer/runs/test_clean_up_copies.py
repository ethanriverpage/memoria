"""Cleaning up copies in Immich from the page."""

import shutil
import sqlite3

import pytest

from tests.viewer.runs.conftest import wait_for, wait_until_over, wait_until_working
from tests.viewer.runs.test_checks import (  # noqa: F401
    configured,
    error_code,
    uploaded,
    wait_until_checked,
)
from viewer.runs.manager import RunError
from viewer.runs.store import RunStore


@pytest.fixture
def set_mode(folders, uploaded):  # noqa: F811
    return (folders.output / uploaded["output"] / "copies-mode").write_text


@pytest.fixture
def clean(manager, uploaded):  # noqa: F811
    """Look for copies or move them, and wait for the result."""

    def clean(expected=None):
        manager.clean_up_copies(uploaded["id"], expected)
        return wait_until_cleaned(manager, uploaded)

    return clean


def wait_until_cleaned(manager, run):
    wait_for(lambda: not manager.get(run["id"])["is_cleaning_up"])
    return manager.get(run["id"])["copies"]


def wait_until_cleaning(manager, run):
    wait_for(lambda: (manager.get(run["id"])["copies"] or {}).get("current"))


class TestSearch:
    def test_shows_the_numbers(self, manager, uploaded, clean):  # noqa: F811
        assert (uploaded["copies"], uploaded["is_cleaning_up"]) == (None, False)
        copies = clean()
        assert (copies["state"], copies["reason"]) == ("finished", None)
        assert (copies["expected"], copies["movable"]) == (None, 3)
        assert (copies["counts"]["extra"], copies["counts"]["moved"]) == (3, 0)
        assert copies["counts"]["left"]["other_time"] == 2
        # The archive check is something else
        run = manager.get(uploaded["id"])
        assert run["check"] == uploaded["check"]
        assert run["earlier_check"] is None

    def test_no_answer(self, set_mode, clean):
        set_mode("immich_unavailable")
        copies = clean()
        assert (copies["state"], copies["counts"], copies["movable"]) == ("failed", None, 0)
        assert "running" in copies["message"]

    def test_not_without_an_upload(self, manager, folders):
        run = wait_until_over(manager, manager.create([folders.export("a")]))
        assert error_code(manager.clean_up_copies, run["id"]) == "NOTHING_TO_CHECK"

    def test_output_is_gone(self, manager, folders, uploaded):  # noqa: F811
        shutil.rmtree(folders.output / uploaded["output"])
        assert error_code(manager.clean_up_copies, uploaded["id"]) == "OUTPUT_MISSING"

    def test_needs_immich(self, manager, uploaded, monkeypatch):  # noqa: F811
        monkeypatch.delenv("IMMICH_API_KEY")
        code = error_code(manager.clean_up_copies, uploaded["id"])
        assert code == "IMMICH_NOT_CONFIGURED"


class TestMove:
    def test_moves_what_was_confirmed(self, manager, uploaded, clean):  # noqa: F811
        clean()
        copies = clean(3)
        assert (copies["state"], copies["expected"]) == ("finished", 3)
        assert copies["counts"]["moved"] == 3
        # They can't be moved twice
        assert copies["movable"] == 0
        assert error_code(manager.clean_up_copies, uploaded["id"], 3) == "COPIES_CHANGED"

    def test_only_after_a_search_with_this_number(
        self, manager, uploaded, set_mode, clean  # noqa: F811
    ):
        for expected in (0, 3):
            code = error_code(manager.clean_up_copies, uploaded["id"], expected)
            assert code == "COPIES_CHANGED"
        clean()
        assert error_code(manager.clean_up_copies, uploaded["id"], 2) == "COPIES_CHANGED"
        set_mode("immich_unavailable")
        clean()
        assert error_code(manager.clean_up_copies, uploaded["id"], 3) == "COPIES_CHANGED"
        set_mode("0")
        clean()
        assert error_code(manager.clean_up_copies, uploaded["id"], 0) == "COPIES_CHANGED"

    def test_nothing_if_the_number_has_changed(self, set_mode, clean):
        clean()
        set_mode("4")
        copies = clean(3)
        assert (copies["state"], copies["reason"]) == ("finished", "copies_changed")
        assert copies["counts"]["moved"] == 0 and "nothing was moved" in copies["message"]
        # The new number can be confirmed
        assert copies["movable"] == 4
        assert clean(4)["counts"]["moved"] == 4

    def test_partly(self, set_mode, clean):
        set_mode("partly")
        clean()
        copies = clean(3)
        assert (copies["state"], copies["counts"]["moved"]) == ("finished", 2)
        assert copies["movable"] == 0

    @pytest.mark.parametrize(
        "mode, state, reason",
        [
            ("trash_off", "failed", "trash_off"),
            ("crash", "interrupted", "stopped_unexpectedly"),
        ],
    )
    def test_failure(self, set_mode, clean, mode, state, reason):
        clean()
        set_mode(mode)
        copies = clean(3)
        assert (copies["state"], copies["reason"]) == (state, reason)
        assert (copies["counts"], copies["movable"]) == (None, 0)
        assert copies["message"]


def test_one_thing_at_a_time(manager, folders, uploaded, set_mode):  # noqa: F811
    id = uploaded["id"]
    set_mode("slow")
    manager.clean_up_copies(id)
    wait_until_cleaning(manager, uploaded)
    run = manager.get(id)
    assert (run["is_cleaning_up"], run["is_checking"]) == (True, False)
    assert error_code(manager.clean_up_copies, id) == "ALREADY_CLEANING_UP"
    assert error_code(manager.start_check, id) == "ALREADY_CLEANING_UP"
    waiting = manager.create([folders.export("a")])
    assert manager.get(waiting["id"])["waits_for_check"]
    assert manager.cancel_check(id, "copies")["copies"]["cancelling"]
    copies = wait_until_cleaned(manager, uploaded)
    assert (copies["state"], copies["counts"]) == ("cancelled", None)
    assert wait_until_over(manager, waiting)["state"] == "succeeded"
    assert manager.get(id)["check"] == uploaded["check"]


def test_not_during_a_check(manager, folders, uploaded):  # noqa: F811
    first = manager.create([folders.export("a", "slow")])
    wait_until_working(manager, first)
    manager.start_check(uploaded["id"])
    code = error_code(manager.clean_up_copies, uploaded["id"])
    assert code == "ALREADY_CHECKING"
    assert error_code(manager.cancel_check, uploaded["id"], "copies") == "CHECK_IS_OVER"


def test_goes_on_after_a_restart(
    manager, make_manager, folders, uploaded, set_mode, clean  # noqa: F811
):
    clean()
    set_mode("slow")
    manager.clean_up_copies(uploaded["id"], 3)
    wait_until_cleaning(manager, uploaded)
    manager.stop()
    manager = make_manager()
    (folders.output / uploaded["output"] / "continue").touch()
    copies = wait_until_cleaned(manager, uploaded)
    assert (copies["expected"], copies["counts"]["moved"]) == (3, 3)


def test_database_of_an_earlier_version(tmp_path):
    path = tmp_path / "runs.db"
    store = RunStore(path)
    store.add_check("check_1", "run_1")
    store.close()
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE checks DROP COLUMN kind")
        db.execute("ALTER TABLE checks DROP COLUMN expected")
    db.close()
    store = RunStore(path)
    assert store.last_check("run_1").id == "check_1"
    assert store.last_check("run_1", kind="copies") is None
    store.close()


def test_api(manager, uploaded):  # noqa: F811
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from viewer.api.routes import runs

    app = FastAPI()
    app.include_router(runs.router)
    app.add_exception_handler(RunError, runs.handle_run_error)
    app.state.runs = manager
    client = TestClient(app)
    path = f"/api/runs/{uploaded['id']}/copies"
    assert client.post(path).status_code == 201
    wait_until_cleaned(manager, uploaded)
    for body in ({}, {"expected": 0}, {"expected": "3"}, {"expected": True}):
        assert client.post(f"{path}/move", json=body).status_code == 422
    answer = client.post(f"{path}/move", json={"expected": 2})
    assert answer.status_code == 409
    assert answer.json()["detail"]["error"]["code"] == "COPIES_CHANGED"
    answer = client.post(f"{path}/move", json={"expected": 3})
    assert (answer.status_code, answer.json()["copies"]["expected"]) == (201, 3)
    assert wait_until_cleaned(manager, uploaded)["counts"]["moved"] == 3
    assert client.post(f"{path}/cancel").status_code == 409
