"""Runs tell the site which files they made."""

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from common.files.written import RECORD_NAME
from tests.helpers.sample_exports import copy_sample_exports
from viewer.api.server import app
from viewer.db import get_connection, init_pool
from viewer.runs.manager import RunManager
from viewer.runs.messages import MessageFolder

from .conftest import wait_for, wait_until_over, wait_until_working

SNAPCHAT = "snapchat-alexrivera-20240610"


def linked():
    with get_connection() as conn:
        rows = conn.execute("SELECT path FROM processed_files ORDER BY path")
        return [row["path"] for row in rows]


@pytest.fixture
def pool(database):
    init_pool(max_size=4)


def add_record(output):
    folder = output / "iMessage/x/messages"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "a.jpg").write_text("x")
    (folder / RECORD_NAME).write_text(json.dumps({"name": "a.jpg", "source": "aa"}))
    return str(folder / "a.jpg")


def test_at_the_start(pool, make_manager, folders, tmp_path):
    first = make_manager()
    for name, mode in (("a", "ok"), ("b", "slow")):
        folders.export(name, mode)
    done = wait_until_over(first, first.create(["a"]))
    stopped = first.create(["b"])
    wait_until_working(first, stopped)
    stopped = first.get(first.cancel(stopped["id"])["id"])
    stopped = wait_until_over(first, stopped)
    assert linked() == []
    first.stop()

    path = add_record(folders.output / done["output"])
    add_record(folders.output / stopped["output"])  # Its files can be cut off
    older = add_record(tmp_path / "older")
    make_manager(older_output=tmp_path / "older")
    wait_for(lambda: linked() == sorted([path, older]))


def test_after_deleting_all_data(pool, make_manager, tmp_path, monkeypatch):
    older = add_record(tmp_path / "older")
    manager = make_manager(linked_output=tmp_path / "older")
    wait_for(lambda: linked() == [older])
    monkeypatch.setattr(app.state, "runs", manager, raising=False)
    assert TestClient(app).post("/api/import/clear", json={}).status_code == 200
    wait_for(lambda: linked() == [older])


@pytest.mark.integration
@pytest.mark.skipif(
    not (shutil.which("exiftool") and shutil.which("ffmpeg")),
    reason="needs exiftool and ffmpeg",
)
def test_real_run(pool, folders):
    """Memories are shown with their overlays, once a run has made them."""
    copy_sample_exports(folders.exports, [SNAPCHAT])
    manager = RunManager(
        folders.data,
        folders.exports,
        folders.output,
        poll_seconds=0.1,
        messages=MessageFolder(folders.exports),
    )
    manager.start()
    try:
        run = manager.create([SNAPCHAT], messages=True)
        assert wait_until_over(manager, run, 120)["state"] == "succeeded"
        wait_for(linked)
        client = TestClient(app)
        items = client.get("/api/media/gallery?limit=100").json()["items"]
        with_overlay = [i for i in items if "?overlay=" in i["media_url"]]
        assert {i["is_video"] for i in with_overlay} == {True, False}
        video = next(i for i in with_overlay if i["is_video"])
        response = client.get(video["media_url"], headers={"Range": "bytes=0-99"})
        assert response.status_code == 206
        assert response.headers["content-type"] == "video/mp4"
        assert client.get(video["thumbnail_url"]).status_code == 200
    finally:
        manager.stop()
