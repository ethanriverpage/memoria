"""Tests for clearing data, missing media files and attachment counts."""

import threading

import pytest

import viewer.db.connection as connection
from viewer.db import close_pool, get_connection, get_transaction, init_database, init_pool


@pytest.fixture
def client(tmp_path):
    """Create a test client on its own database, with a live connection pool."""
    from fastapi.testclient import TestClient
    from viewer.api.server import app

    original_path = connection._DATABASE_PATH
    init_database(tmp_path / "messages.db")
    init_pool(max_size=4)
    yield TestClient(app)
    close_pool()
    connection._DATABASE_PATH = original_path


def _add_attachment(source_path):
    with get_transaction() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO attachments (id, message_id, source_path, mime_type) "
            "VALUES ('att-1', 'msg-1', ?, 'image/jpeg')",
            (str(source_path),),
        )


def _fill_pool(size):
    """Open several pooled connections at once, then return them all."""
    held = [get_connection() for _ in range(size)]
    for item in held:
        item.__enter__()
    for item in held:
        item.__exit__(None, None, None)


def test_clear_leaves_no_connection_on_old_database(client, tmp_path):
    _add_attachment(tmp_path / "photo.jpg")
    _fill_pool(4)

    assert client.post("/api/import/clear", json={}).status_code == 200

    held = [get_connection() for _ in range(4)]
    try:
        counts = [
            item.__enter__().execute("SELECT COUNT(*) FROM attachments").fetchone()[0]
            for item in held
        ]
    finally:
        for item in held:
            item.__exit__(None, None, None)
    assert counts == [0, 0, 0, 0]


def test_exclusive_waits_for_connections_in_use(client):
    entered = threading.Event()

    def replace_database():
        with connection.exclusive_database_access():
            entered.set()

    with get_connection():
        worker = threading.Thread(target=replace_database)
        worker.start()
        assert not entered.wait(0.2)
    worker.join(timeout=5)
    assert entered.is_set()

    with get_connection() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1


def test_exclusive_times_out_and_pool_recovers(client):
    with get_connection():
        with pytest.raises(TimeoutError):
            with connection.exclusive_database_access(timeout=0.05):
                pass
    with get_connection() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1


def test_missing_media_file_returns_404(client, tmp_path):
    _add_attachment(tmp_path / "moved.jpg")

    response = client.get("/api/media/attachments/att-1")

    assert response.status_code == 404
    assert response.json()["detail"]["error"]["code"] == "MEDIA_NOT_FOUND"


def test_stats_include_attachment_count(client, tmp_path):
    _add_attachment(tmp_path / "photo.jpg")

    response = client.get("/api/stats")

    assert response.json()["total_attachments"] == 1
    assert response.headers["cache-control"] == "no-store"


def test_clear_deletes_unpacked_zips_only(client, tmp_path):
    from viewer.processors.snapchat import unpacked_exports_folder

    other = tmp_path / "import/snapchat/export/mydata~1.zip"
    for path in (unpacked_exports_folder() / "export/photo.jpg", other):
        path.parent.mkdir(parents=True)
        path.touch()
    assert client.post("/api/import/clear", json={}).status_code == 200
    assert not unpacked_exports_folder().exists()
    assert other.is_file()
