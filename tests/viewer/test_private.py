"""Other users of the computer can't read the data of the site."""

import os
import stat

import pytest

import viewer.db.connection as connection
from viewer import auth, serve
from viewer.db import init_database


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture(autouse=True)
def usual_permissions(monkeypatch):
    before = os.umask(0o022)
    monkeypatch.setattr(connection, "_DATABASE_PATH", connection._DATABASE_PATH)
    yield
    os.umask(before)


@pytest.fixture
def start_site(monkeypatch):
    """Run memoria serve up to the point where it would wait for requests."""
    import uvicorn
    from fastapi.testclient import TestClient

    def run(site, **kwargs):
        with TestClient(site):
            pass

    monkeypatch.setattr(uvicorn, "run", run)
    for name in ("DATABASE_PATH", "IMPORT_ROOT"):
        monkeypatch.setenv(name, "")

    def start(data, *options):
        assert serve.main(["--data", str(data), "--no-login", *options]) == 0

    return start


def test_new_data(tmp_path, start_site):
    data = tmp_path / "new/data"
    start_site(data)
    assert mode(data) == 0o700
    assert mode(data / "messages.db") == 0o600


def test_existing_data_is_tightened(tmp_path, start_site):
    data = tmp_path / "data"
    data.mkdir(mode=0o755)
    (data / "messages.db").touch(mode=0o644)
    assert (mode(data), mode(data / "messages.db")) == (0o755, 0o644)
    start_site(data)
    assert (mode(data), mode(data / "messages.db")) == (0o700, 0o600)


def test_output_is_left_alone(tmp_path, start_site):
    for name in ("exports", "output"):
        (tmp_path / name).mkdir(mode=0o755)
    start_site(
        tmp_path / "data",
        *("--run-exports", str(tmp_path / "exports")),
        *("--run-output", str(tmp_path / "output")),
    )
    assert mode(tmp_path / "output") == 0o755


def test_password_comes_first(tmp_path):
    auth.set_password(tmp_path / "data/password.json", "correct horse")
    assert mode(tmp_path / "data") == 0o700


def test_database_made_again_after_clearing(tmp_path):
    path = tmp_path / "messages.db"
    init_database(path)
    path.unlink()
    init_database()
    assert mode(path) == 0o600


def test_drive_without_permissions(tmp_path, monkeypatch, caplog):
    path = tmp_path / "messages.db"
    path.touch(mode=0o644)

    def refuse(self, mode):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(type(path), "chmod", refuse)
    init_database(path)
    assert "may be able to read" in caplog.text
