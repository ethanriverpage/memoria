"""Runs that add messages to the site."""

import os
import shutil
import signal
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import viewer.db.connection as connection
from tests.helpers.sample_exports import SAMPLES
from viewer import update_paths
from viewer.api.dependencies import get_import_coordinator, get_import_history
from viewer.api.server import app
from viewer.db import get_connection, get_transaction
from viewer.db.enums import ImportStatus
from viewer.db.models import ImportLog
from viewer.locks import Locked, database_job
from viewer.pipeline.history import ImportHistoryManager
from viewer.pipeline.message_writer import MessageWriter
from viewer.runs.manager import RunError, RunManager, RunsOff
from viewer.runs.messages import MessageFolder
from viewer.runs.processes import find_processes
from viewer.runs.store import RunStore

from .conftest import wait_for, wait_until_over

SLOW = Path(__file__).with_name("slow_import.py")
MAC = "imessage-mac-20251202"
OFF = RunsOff("NOT_SET_UP", "Processing is off.")

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture
def make(make_manager, folders):
    def make(**options):
        return make_manager(**{"messages": MessageFolder(folders.exports), **options})

    return make


@pytest.fixture
def slow(monkeypatch):
    """Use imports that wait after the first message, or do something else."""
    command = RunManager._import_command

    def use(mode="wait"):
        monkeypatch.setenv("IMPORT_TEST_MODE", mode)
        monkeypatch.setattr(
            RunManager,
            "_import_command",
            staticmethod(
                lambda *args: [sys.executable, str(SLOW), *command(*args)[3:]]
            ),
        )

    return use


@pytest.fixture
def mac(folders):
    shutil.copytree(SAMPLES / MAC, folders.exports / MAC)
    (folders.exports / MAC / "mode").write_text("ok")
    return MAC


def count(table="messages"):
    with get_connection() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def messages_of(manager, run):
    return manager.get(run["id"])["messages"]


def wait_until_adding(manager, run):
    wait_for(lambda: (messages_of(manager, run)["current"] or {}).get("added"))


def importing(manager, name=MAC, **options):
    return manager.create([name], **{"messages": True, "process": False, **options})


class TestSteps:
    def test_only_messages(self, make, mac, folders):
        manager = make()
        run = wait_until_over(manager, importing(manager))
        assert (run["state"], run["messages"]["state"]) == ("succeeded", "succeeded")
        assert run["messages"]["added"] == count() > 0
        assert run["output"] is None and not run["output_is_partial"]
        assert list(folders.output.iterdir()) == []
        assert run["progress"]["current"] is None
        assert manager.problems(run["id"]) == []
        (item,) = manager.list_exports()
        assert item["messages"]["added"] == count()
        assert item["messages"]["last_run"]["id"] == run["id"]
        assert item["last_run"] is None

    def test_again_adds_nothing_twice(self, make, mac):
        manager = make()
        added = wait_until_over(manager, importing(manager))["messages"]["added"]
        again = wait_until_over(manager, importing(manager))["messages"]
        assert (again["added"], again["skipped"], count()) == (0, added, added)

    def test_messages_then_files(self, make, mac):
        manager = make()
        run = wait_until_over(manager, importing(manager, process=True))
        assert (run["state"], run["messages"]["state"]) == ("succeeded", "succeeded")
        assert run["output"]
        stored = manager._db.get(run["id"])
        assert stored.messages_finished_at <= stored.process_started_at

    def test_import_fails_and_files_are_processed(self, make, mac, slow):
        slow("fail")
        manager = make()
        run = wait_until_over(manager, importing(manager, process=True))
        assert run["state"] == "succeeded"
        assert run["messages"]["state"] == "failed"
        assert run["messages"]["reason"] == "import_failed"
        assert run["messages"]["error"] == f"{MAC}: Bad file x"  # No whole path

    def test_database_needs_a_repair(self, make, folders):
        name = "instagram-alexrivera-20251007"
        shutil.copytree(SAMPLES / name, folders.exports / name)
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO conversations (id, platform, platform_id)"
                " VALUES ('old', 'instagram', 'alex_1234567890')"
            )
            conn.commit()
        manager = make()
        run = wait_until_over(manager, importing(manager, name))
        assert run["state"] == "failed"
        assert "memoria.py repair-instagram" in run["messages"]["message"]
        assert run["message"] == run["messages"]["message"]
        assert run["messages"]["error"] is None
        assert count() == 0

    def test_processing_fails_after_the_import(self, make, mac, folders):
        (folders.exports / MAC / "mode").write_text("crash")
        manager = make()
        run = wait_until_over(manager, importing(manager, process=True))
        assert run["state"] == "failed"
        assert run["messages"]["state"] == "succeeded"
        assert count() == run["messages"]["added"]

    def test_space_is_only_needed_for_files(self, make, mac, monkeypatch):
        manager = make()
        monkeypatch.setattr(manager, "free_space", lambda: 0)
        run = wait_until_over(manager, importing(manager))
        assert run["state"] == "succeeded"
        run = wait_until_over(manager, importing(manager, process=True))
        assert (run["state"], run["reason"]) == ("failed", "not_enough_space")
        assert run["messages"]["state"] == "succeeded"
        assert run["output"] is None

    def test_replace(self, make, mac, folders):
        phone = "imessage-iph13p-20251101"
        shutil.copytree(SAMPLES / phone, folders.exports / phone)
        manager = make()
        wait_until_over(manager, importing(manager, phone))
        run = wait_until_over(manager, importing(manager, replace_messages=True))
        assert run["messages"]["replaces"] and run["messages"]["added"] == count()
        items = {item["name"]: item["messages"] for item in manager.list_exports()}
        assert (items[phone]["added"], items[MAC]["added"]) == (None, count())

    @pytest.mark.parametrize("missing", [False, True])
    def test_replaces_only_with_messages(self, make, mac, folders, missing):
        (folders.exports / "contacts.vcf").write_text("BEGIN:VCARD\nEND:VCARD\n")
        manager = make()
        wait_until_over(manager, importing(manager))
        before = count()
        names = ["contacts.vcf"]
        with database_job(connection.get_db_path(), "test"):
            if missing:
                names.append(MAC)
            run = manager.create(
                names, process=False, messages=True, replace_messages=True
            )
            wait_for(lambda: find_processes(run["id"]))
            if missing:
                shutil.rmtree(folders.exports / MAC)
        run = wait_until_over(manager, run)
        assert run["state"] == "failed"
        assert "Nothing was deleted" in run["messages"]["error"]
        assert count() == before > 0

    def test_contacts_next_to_the_exports(self, make, mac, folders):
        card = "BEGIN:VCARD\nFN:Alex\nTEL:+15550100\nEND:VCARD\n"
        (folders.exports / "contacts.vcf").write_text(card)
        manager = make()
        items = {item["name"]: item for item in manager.list_exports()}
        assert items["contacts.vcf"]["messages"]["platforms"] == ["contacts"]
        assert not items["contacts.vcf"]["can_process"]
        run = wait_until_over(manager, importing(manager, "contacts.vcf"))
        assert run["state"] == "succeeded"
        assert run["messages"]["contacts_added"] == 1

    def test_export_is_gone(self, make, mac, folders):
        manager = make()
        with database_job(connection.get_db_path(), "test"):
            first = importing(manager)
            second = importing(manager)
            (folders.exports / MAC).rename(folders.exports.parent / "away")
            manager.cancel(first["id"])
        run = wait_until_over(manager, second)
        assert (run["state"], run["reason"]) == ("failed", "export_unavailable")
        assert run["message"]


class TestChoices:
    @pytest.mark.parametrize(
        ("options", "code"),
        [
            ({"process": False}, "NOTHING_TO_DO"),
            ({"process": False, "messages": True, "upload": True}, "NOTHING_TO_UPLOAD"),
            ({"replace_messages": True}, "NO_NEW_MESSAGES"),
        ],
    )
    def test_nothing_or_nonsense(self, make, mac, options, code):
        with pytest.raises(RunError) as error:
            make().create([MAC], **options)
        assert (error.value.status, error.value.code) == (422, code)

    def test_export_without_messages(self, make, folders):
        manager = make()
        folders.export("a")
        with pytest.raises(RunError) as error:
            importing(manager, "a")
        assert (error.value.status, error.value.code) == (409, "NO_MESSAGES")

    @pytest.mark.parametrize(
        ("sample", "platforms"),
        [
            ("discord", ["discord"]),
            (
                "google-alexrivera-20251007",
                ["google_chat", "google_photos", "google_voice"],
            ),
            ("imessage-mac", ["imessage"]),
            ("instagram-alexrivera-20210105", ["instagram_media"]),
            ("instagram-alexrivera-20251007", ["instagram", "instagram_media"]),
            ("snapchat-alexrivera-20251017", ["snapchat"]),
            ("snapchat-alexrivera-20240610", ["snapchat_memories"]),
        ],
    )
    def test_offers_what_is_there(self, make, folders, sample, platforms):
        name = next(
            p.name for p in sorted(SAMPLES.iterdir()) if p.name.startswith(sample)
        )
        shutil.copytree(SAMPLES / name, folders.exports / name)
        (item,) = make().list_exports()
        assert item["messages"]["platforms"] == platforms
        assert item["messages"]["estimated"] > 0
        assert item["messages"]["added"] is None and not item["messages"]["is_complete"]
        assert item["can_process"]

    def test_added_before_everything_could_be_shown(self, make, folders):
        name = "google-alexrivera-20251007"
        shutil.copytree(SAMPLES / name, folders.exports / name)
        manager = make()
        run = wait_until_over(manager, importing(manager, name))
        (item,) = manager.list_exports()
        assert item["messages"]["added"] == run["messages"]["added"] > 0
        assert item["messages"]["is_complete"]
        with get_transaction() as conn:
            conn.execute("DELETE FROM media_items")
            conn.execute("DELETE FROM exports WHERE platform = 'google_photos'")
        (item,) = manager.list_exports()
        assert 0 < item["messages"]["added"] < run["messages"]["added"]
        assert not item["messages"]["is_complete"]

    def test_without_media(self, make, folders):
        shutil.copytree(
            SAMPLES / "google-alexrivera-20251007",
            folders.exports / "google-x",
            ignore=lambda _, names: [
                n
                for n in names
                if n == "Google Photos" or Path(n).suffix.lower() not in ("", ".json")
            ],
        )
        (item,) = make().list_exports()
        assert item["messages"] and not item["can_process"]

    def test_sorted_into_platforms(self, make, folders):
        shutil.copytree(SAMPLES / MAC, folders.exports / "imessage" / MAC)
        manager = make()
        (item,) = manager.list_exports()
        assert item["name"] == MAC and not item["can_process"]
        assert wait_until_over(manager, importing(manager))["state"] == "succeeded"

    def test_link_out_of_the_folder(self, make, folders):
        shutil.copytree(SAMPLES / MAC, folders.exports.parent / "secret")
        (folders.exports / "link").symlink_to(folders.exports.parent / "secret")
        manager = make()
        assert manager.list_exports() == []
        with pytest.raises(RunError) as error:
            importing(manager, "link")
        assert error.value.status == 404

    def test_two_folders(self, make, folders, mac, tmp_path):
        """Messages can come from other exports than those that are processed."""
        shutil.copytree(SAMPLES / MAC, tmp_path / "import/imessage" / MAC)
        shutil.copytree(SAMPLES / MAC, tmp_path / "import/imessage/other")
        manager = make(messages=MessageFolder(tmp_path / "import"))
        items = {item["name"]: item for item in manager.list_exports()}
        assert set(items) == {MAC, "other"}
        assert items[MAC]["messages"] and items[MAC]["can_process"]
        assert items["other"]["messages"] and not items["other"]["can_process"]


class TestCancel:
    def test_keeps_what_was_added(self, make, mac, slow):
        slow()
        manager = make()
        run = importing(manager, process=True)
        wait_until_adding(manager, run)
        manager.cancel(run["id"])
        run = wait_until_over(manager, run)
        assert (run["state"], run["messages"]["state"]) == ("cancelled", "cancelled")
        assert run["output"] is None
        assert run["messages"]["added"] == count() > 0
        with get_connection() as conn:  # It was finalized
            query = "SELECT SUM(message_count) FROM conversations"
            assert conn.execute(query).fetchone()[0] == count()

    def test_while_it_waits(self, make, mac):
        manager = make()
        with database_job(connection.get_db_path(), "test"):
            run = importing(manager)
            wait_for(lambda: find_processes(run["id"]))
            manager.cancel(run["id"])
            assert wait_until_over(manager, run)["state"] == "cancelled"
        assert count() == 0

    def test_while_it_starts(self, make, mac, folders, slow):
        slow("deaf")
        manager = make()
        run = importing(manager)
        wait_for((folders.data / "runs" / run["id"] / "starting").exists)
        manager.cancel(run["id"])
        assert wait_until_over(manager, run)["state"] == "cancelled"

    def test_before_it_starts(self, make, mac, folders, slow):
        slow()
        manager = make()
        first = importing(manager)
        second = importing(manager)
        run = manager.cancel(second["id"])
        assert (run["state"], run["messages"]["state"]) == ("cancelled", "cancelled")
        manager.cancel(first["id"])

    def test_nothing_is_deleted_first(self, make, mac):
        manager = make()
        wait_until_over(manager, importing(manager))
        before = count()
        with database_job(connection.get_db_path(), "test"):
            run = importing(manager, replace_messages=True)
            wait_for(lambda: find_processes(run["id"]))
            manager.cancel(run["id"])
        wait_until_over(manager, run)
        assert count() == before


class TestRestart:
    def test_goes_on_without_the_site(self, make, mac, slow, folders):
        slow()
        before = make()
        run = importing(before, process=True)
        wait_until_adding(before, run)
        before.stop()
        assert find_processes(run["id"])
        after = make()
        assert messages_of(after, run)["state"] == "running"
        (folders.data / "runs" / run["id"] / "continue").touch()
        run = wait_until_over(after, run)
        assert (run["state"], run["messages"]["state"]) == ("succeeded", "succeeded")
        assert run["messages"]["added"] == count() > 1

    def test_ends_while_the_site_is_off(self, make, mac, slow, folders):
        slow()
        before = make()
        run = importing(before, process=True)
        wait_until_adding(before, run)
        before.stop()
        (folders.data / "runs" / run["id"] / "continue").touch()
        wait_for(lambda: not find_processes(run["id"]))
        run = wait_until_over(make(), run)
        assert (run["state"], run["messages"]["state"]) == ("succeeded", "succeeded")

    def test_killed_while_the_site_is_off(self, make, mac, slow):
        slow()
        before = make()
        run = importing(before)
        wait_until_adding(before, run)
        before.stop()
        for process in find_processes(run["id"]):
            os.kill(process.pid, signal.SIGKILL)
        run = wait_until_over(make(), run)
        assert (run["state"], run["reason"]) == ("interrupted", "site_was_stopped")
        assert ImportHistoryManager().get_log(run["id"]).status == ImportStatus.FAILED
        with database_job(connection.get_db_path(), "test"):
            pass  # The lock went with the process

    def test_crash(self, make, mac, slow):
        slow("crash")
        manager = make()
        run = wait_until_over(manager, importing(manager))
        assert (run["state"], run["reason"]) == ("failed", "stopped_unexpectedly")
        assert run["message"]


class TestWithoutProcessing:
    @pytest.mark.parametrize("detached", [True, False])
    def test_messages_only(self, folders, mac, detached):
        """Without the folders for runs, without a login, and on Windows."""
        manager = RunManager(
            folders.data,
            None,
            None,
            poll_seconds=0.05,
            messages=MessageFolder(folders.exports),
            processing_off=OFF,
            detached=detached,
        )
        manager.start()
        try:
            (item,) = manager.list_exports()
            assert item["messages"] and not item["can_process"]
            with pytest.raises(RunError) as error:
                manager.create([MAC])
            assert error.value.code == "NOT_SET_UP"
            run = wait_until_over(manager, importing(manager))
            assert run["state"] == "succeeded" and count() == run["messages"]["added"]
            assert manager.free_space() is None
        finally:
            manager.stop()

    def test_thread_ends_with_the_site(self, make, mac):
        before = make(processing_off=OFF, detached=False)
        with database_job(connection.get_db_path(), "test"):
            run = importing(before)
            wait_for(lambda: messages_of(before, run)["current"])
            before.stop()
        run = wait_until_over(make(processing_off=OFF, detached=False), run)
        assert (run["state"], run["reason"]) == ("interrupted", "site_was_stopped")

    def test_thread_can_be_cancelled(self, make, mac):
        manager = make(processing_off=OFF, detached=False)
        with database_job(connection.get_db_path(), "test"):
            run = importing(manager)
            wait_for(lambda: messages_of(manager, run)["current"])
            manager.cancel(run["id"])
            assert wait_until_over(manager, run)["state"] == "cancelled"

    def test_turned_off_meanwhile(self, make, mac, slow, folders):
        slow()
        before = make()
        run = importing(before, process=True)
        wait_until_adding(before, run)
        before.stop()
        (folders.data / "runs" / run["id"] / "continue").touch()
        run = wait_until_over(make(processing_off=OFF), run)
        assert (run["state"], run["reason"]) == ("failed", "processing_off")
        assert run["messages"]["state"] == "succeeded"


class TestApi:
    """The older endpoints for imports, which memoria-viewer uses too."""

    @pytest.fixture
    def client(self, monkeypatch, folders):
        get_import_coordinator.cache_clear()
        get_import_history.cache_clear()
        monkeypatch.setenv("IMPORT_ROOT", str(folders.exports))
        yield TestClient(app)
        app.state.runs = None
        get_import_coordinator.cache_clear()

    def test_import(self, client, make, mac):
        manager = app.state.runs = make()
        body = {"export_paths": None, "full_reimport": False}
        run = client.post("/api/import/start", json=body).json()
        run = wait_until_over(manager, {"id": run["import_id"]})
        assert run["state"] == "succeeded"
        history = client.get("/api/import/history").json()["items"]
        assert [log["import_id"] for log in history] == [run["id"]]
        assert client.get("/api/import/status").json()["status"] != "running"

    def test_conflicts(self, client, make, mac, slow):
        slow()
        manager = app.state.runs = make()
        run = importing(manager)
        wait_until_adding(manager, run)
        for path in ("clear", "start"):
            response = client.post(f"/api/import/{path}", json={})
            assert response.status_code == 409
            assert response.json()["detail"]["error"]["code"] == "IMPORT_IN_PROGRESS"
        status = client.get("/api/import/status").json()
        assert (status["import_id"], status["status"]) == (run["id"], "running")
        assert client.post("/api/import/cancel").json()["import_id"] == run["id"]
        assert wait_until_over(manager, run)["state"] == "cancelled"
        assert client.post("/api/import/cancel").status_code == 400
        assert client.post("/api/import/clear").status_code == 200
        # What was done stays visible
        assert manager.get(run["id"])["messages"]["added"]

    def test_new_messages_are_announced(self, client, make, mac, slow, folders):
        slow()
        manager = app.state.runs = make()
        assert client.get("/api/conversations").json()["total"] == 0
        assert manager.messages_status() == {
            "enabled": True,
            "active": False,
            "version": None,
        }
        run = importing(manager)
        wait_until_adding(manager, run)
        assert manager.messages_status()["active"]
        (folders.data / "runs" / run["id"] / "continue").touch()
        wait_until_over(manager, run)
        status = manager.messages_status()
        assert not status["active"] and status["version"]
        assert client.get("/api/conversations").json()["total"] > 0

    def test_start_of_the_site_leaves_the_import_alone(
        self, make, mac, slow, monkeypatch
    ):
        slow()
        manager = make()
        run = importing(manager)
        wait_until_adding(manager, run)
        monkeypatch.setenv("DATABASE_PATH", str(connection.get_db_path()))
        app.state.runs = None
        with TestClient(app):
            log = ImportHistoryManager().get_log(run["id"])
            assert log.status == ImportStatus.RUNNING
        manager.cancel(run["id"])
        wait_until_over(manager, run)


def test_paths_are_not_changed_during_an_import(folders, tmp_path, capsys):
    with database_job(folders.data / "messages.db", "import"):
        args = [str(tmp_path / "old"), str(tmp_path), "--data", str(folders.data)]
        assert update_paths.main([*args, "--apply"]) == 1
        assert "still being added" in capsys.readouterr().err


def test_lock_names_the_job(tmp_path):
    database = tmp_path / "messages.db"
    with database_job(database, "import"):
        with pytest.raises(Locked) as error:
            with database_job(database, "other"):
                pass
    assert error.value.job == "import"
    with database_job(database, "other"):
        pass


class TestHistory:
    def test_runs_of_the_first_version(self, folders):
        path = folders.data / "runs.db"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                "CREATE TABLE runs (number INTEGER PRIMARY KEY AUTOINCREMENT,"
                " id TEXT NOT NULL UNIQUE, state TEXT NOT NULL, exports TEXT NOT NULL,"
                " upload INTEGER NOT NULL, output TEXT NOT NULL,"
                " created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,"
                " cancel_requested_at TEXT, pid INTEGER, reason TEXT,"
                " upload_result TEXT, upload_reason TEXT, events_end INTEGER,"
                " progress TEXT);"
                "INSERT INTO runs (id, state, exports, upload, output, created_at,"
                " started_at, finished_at) VALUES ('run_0123456789ab', 'succeeded',"
                " '[\"a\"]', 1, 'out', '2026-01-01T00:00:00.000+00:00',"
                " '2026-01-01T00:00:01.000+00:00', '2026-01-01T00:00:02.000+00:00');"
            )
        for _ in range(2):  # The second time, there is nothing left to do
            store = RunStore(path)
            (run,) = store.recent(10)
            store.close()
        assert (run.id, run.process, run.messages) == ("run_0123456789ab", True, False)
        assert run.upload and run.messages_state is None and run.is_over

    def test_earlier_imports(self, make, mac):
        old = ImportLog(
            id="0a1b2c3d-4e5f-6071-8293-a4b5c6d7e8f9",
            status=ImportStatus.COMPLETED,
            export_paths=["/somewhere/google/google-x/Takeout", "/somewhere/a"],
            messages_added=5,
        )
        old.completed_at = old.started_at
        MessageWriter().save_import_log(old)
        first = make()
        assert first.recent(10)[0]["messages"]["added"] == 5
        run = wait_until_over(first, importing(first))
        first.stop()
        manager = make()
        runs = manager.recent(10)
        assert [r["id"] for r in runs] == [run["id"], "run_0a1b2c3d4e5f"]
        assert runs[1]["exports"] == ["google-x", "a"]
        assert (runs[1]["state"], runs[1]["process"]) == ("succeeded", False)
        assert [r["id"] for r in manager.recent(10, run["id"])] == [runs[1]["id"]]
        assert manager.get(runs[1]["id"])["output"] is None
