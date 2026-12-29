"""Fixtures for tests of runs."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import viewer.db.connection as connection
from viewer.db import close_pool, init_database
from viewer.runs.manager import RunManager
from viewer.runs.processes import find_processes

FAKE = Path(__file__).with_name("fake_memoria.py")


def wait_for(condition, seconds=30):
    """Wait until condition() is true and return its value."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("Waited too long")


class Folders:
    def __init__(self, root: Path):
        self.data = root / "data"
        self.exports = root / "exports"
        self.output = root / "output"
        for path in (self.data, self.exports, self.output):
            path.mkdir()

    def export(self, name: str, mode: str = "ok") -> str:
        (self.exports / name).mkdir()
        (self.exports / name / "mode").write_text(mode)
        return name


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("IMMICH", "MEMORIA", "DEDUP", "CROSS_", "PREPROC")):
            monkeypatch.delenv(name)


@pytest.fixture
def folders(tmp_path):
    return Folders(tmp_path)


@pytest.fixture
def database(folders, monkeypatch):
    """The database with the messages, in the data folder."""
    close_pool()
    monkeypatch.setattr(connection, "_DATABASE_PATH", None)
    path = folders.data / "messages.db"
    init_database(path)
    yield path
    close_pool()


@pytest.fixture
def make_manager(folders, monkeypatch):
    """Start managers that use the fake memoria, and clean up after them."""
    managers = []
    command = RunManager._command

    def use_fake(self, *args):
        found = command(self, *args)
        return [sys.executable, str(FAKE), *found[2:]]

    monkeypatch.setattr(RunManager, "_command", use_fake)

    def make(**options):
        defaults = {"poll_seconds": 0.05, "stop_seconds": 1.0, "show_names": True}
        options = {**defaults, **options}
        manager = RunManager(folders.data, folders.exports, folders.output, **options)
        managers.append(manager)
        manager.start()
        return manager

    yield make
    for manager in managers:
        manager.stop()
    for path in (folders.data / "runs").glob("*_*"):
        for process in find_processes(path.name):
            try:
                os.kill(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.fixture
def manager(make_manager):
    return make_manager()


@pytest.fixture
def bystander():
    """A process of its own that must survive."""
    process = subprocess.Popen(["sleep", "120"], start_new_session=True)
    yield process
    process.kill()
    process.wait()


def state_of(manager, run):
    return manager.get(run["id"])["state"]


def wait_until_over(manager, run, seconds=30):
    wait_for(lambda: state_of(manager, run) not in ("queued", "running"), seconds)
    return manager.get(run["id"])


def wait_until_working(manager, run):
    """Wait until the run has reported progress."""
    wait_for(lambda: manager.get(run["id"])["progress"]["current"])
