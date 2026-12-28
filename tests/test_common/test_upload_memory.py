"""The list of uploads."""

import sqlite3
import stat
import subprocess
import sys
import threading
import time

import pytest

from common.upload.memory import (
    Confirmed,
    Remembered,
    UploadMemory,
    database_path,
    server_name,
)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "new/folder/uploads.db"


def test_remembers_confirmed_files(path):
    memory = UploadMemory(path, "http://a", "user")
    assert memory.remember([Confirmed("m1", "s1", "asset1")], uploaded_now=True) == 1
    assert memory.remember([Confirmed("m1", "s1", "asset1")], uploaded_now=False) == 0
    memory.close()
    memory = UploadMemory(path, "http://a", "user")
    assert memory.find(["m1", "m2"]) == {"m1": [Remembered("s1", "asset1", "m1")]}
    row = memory._db.execute("SELECT uploaded_at, remembered_at FROM uploads").fetchone()
    assert all(row)
    # A new asset for the same file replaces the old one
    memory.remember([Confirmed("m1", "s1", "asset2")], uploaded_now=False)
    assert memory.find(["m1"]) == {"m1": [Remembered("s1", "asset2", "m1")]}
    # Another file with the same media is a second entry
    memory.remember([Confirmed("m1", "s2", "asset3")], uploaded_now=False)
    assert len(memory.find(["m1"])["m1"]) == 2


def test_attempts_are_not_uploads(path):
    memory = UploadMemory(path, "http://a", "user")
    memory.start_uploading([("m1", "s1"), ("m2", "s2")])
    assert memory._db.execute("SELECT * FROM uploads").fetchall() == []
    assert memory.find(["m1"]) == {"m1": [Remembered("s1", None, "m1")]}
    memory.remember([Confirmed("m1", "s1", "asset")], uploaded_now=True)
    assert memory.find(["m1"]) == {"m1": [Remembered("s1", "asset", "m1")]}
    assert len(memory._db.execute("SELECT * FROM attempts").fetchall()) == 1


def test_accounts_and_servers_are_separate(path):
    UploadMemory(path, "http://a", "user1").remember(
        [Confirmed("m1", "s1", "asset")], uploaded_now=True
    )
    assert UploadMemory(path, "http://a", "user2").find(["m1"]) == {}
    # The same account under another address: known, but with its own entries
    other = UploadMemory(path, "http://b", "user1")
    assert other.find(["m1"]) == {"m1": [Remembered("s1", "asset", "m1")]}
    other.remember([Confirmed("m1", "s1", "asset-b")], uploaded_now=True)
    first = UploadMemory(path, "http://a", "user1").find(["m1"])["m1"]
    assert first == [Remembered("s1", "asset", "m1"), Remembered("s1", "asset-b", "m1")]
    assert other.find(["m1"])["m1"][0].asset_id == "asset-b"


def test_only_the_user_can_read_it(path):
    memory = UploadMemory(path, "http://a", "user")
    with memory.exclusive():
        files = list(path.parent.iterdir())
        assert len(files) >= 2
        for file in files:
            assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_many_hashes(path):
    memory = UploadMemory(path, "http://a", "user")
    files = [Confirmed(f"m{i}", f"s{i}", f"a{i}") for i in range(2500)]
    memory.remember(files, uploaded_now=False)
    assert len(memory.find([f.media_hash for f in files])) == 2500


def test_broken_database(tmp_path):
    (tmp_path / "uploads.db").write_text("not a database" * 100)
    with pytest.raises(sqlite3.Error):
        UploadMemory(tmp_path / "uploads.db", "http://a", "user")


def test_one_upload_at_a_time(path):
    first, second = (UploadMemory(path, "http://a", "user") for _ in range(2))
    order = []

    def wait():
        with second.exclusive():
            order.append("second")

    with first.exclusive():
        thread = threading.Thread(target=wait)
        thread.start()
        time.sleep(0.7)
        order.append("first")
    thread.join(10)
    assert order == ["first", "second"]


def test_lock_ends_with_its_process(path):
    code = (
        "import sys, os; from pathlib import Path;"
        "from common.upload.memory import UploadMemory;"
        "m = UploadMemory(Path(sys.argv[1]), 'http://a', 'user');"
        "m.exclusive().__enter__(); os.kill(os.getpid(), 9)"
    )
    assert subprocess.run([sys.executable, "-c", code, str(path)]).returncode == -9
    with UploadMemory(path, "http://a", "user").exclusive():
        pass


@pytest.mark.parametrize(
    "url, name",
    [
        ("http://Photos.example:2283/api/", "http://photos.example:2283"),
        ("https://user:secret@photos.example/immich/api?key=secret", "https://photos.example/immich"),
        ("photos.example", "http://photos.example"),
        ("http://[::1]:2283", "http://[::1]:2283"),
    ],
)
def test_server_name(url, name):
    assert server_name(url) == name


def test_default_place_does_not_depend_on_the_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("UPLOAD_DATABASE_PATH")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert database_path() == tmp_path / "memoria/uploads.db"
