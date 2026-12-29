"""Exports with several platforms, and media without messages, from import to API."""

import json
import shutil

import pytest
from fastapi.testclient import TestClient

import viewer.db.connection as connection
from tests.helpers.sample_exports import SAMPLES
from viewer import update_paths
from viewer.api.server import app
from viewer.db import close_pool, get_connection, init_database, init_pool
from viewer.db.enums import ImportStatus
from viewer.pipeline.coordinator import ImportCoordinator

GOOGLE = "google-alexrivera-20251007"
PLATFORMS = ["google_chat", "google_photos", "google_voice"]


@pytest.fixture
def data(tmp_path, monkeypatch):
    close_pool()
    monkeypatch.setattr(connection, "_DATABASE_PATH", None)
    folder = tmp_path / "data"
    folder.mkdir()
    init_database(folder / "messages.db")
    init_pool(max_size=4)
    yield folder
    close_pool()


@pytest.fixture
def client(data):
    return TestClient(app)


def run_import(root, **options):
    return ImportCoordinator(root).run(**options)


def rows(query, *values):
    with get_connection() as conn:
        return [tuple(row) for row in conn.execute(query, values)]


def add_photos(root, export, **albums):
    """Make an export with photos, given as the content of each by name."""
    for album, files in albums.items():
        folder = root / export / "Google Photos" / album
        folder.mkdir(parents=True)
        for name, content in files.items():
            (folder / name).write_bytes(content)
    return root / export


class TestSeveralPlatforms:
    def test_one_folder(self, data, tmp_path):
        shutil.copytree(SAMPLES / GOOGLE, tmp_path / "import" / GOOGLE)
        log = run_import(tmp_path / "import")
        assert log.status == ImportStatus.COMPLETED and not log.messages_failed
        assert log.export_paths == [str(tmp_path / "import" / GOOGLE)]
        found = rows("SELECT platform, path, message_count FROM exports ORDER BY platform")
        assert [row[0] for row in found] == PLATFORMS
        assert len({row[1] for row in found}) == 3 and found[0][1] == GOOGLE
        assert sum(row[2] for row in found) == log.messages_added

        again = run_import(tmp_path / "import")
        assert again.messages_added == again.messages_failed == 0
        assert len(rows("SELECT 1 FROM exports")) == 3

        full = run_import(tmp_path / "import", full_reimport=True)
        assert full.messages_added == log.messages_added

    def test_moved(self, data, tmp_path):
        old = tmp_path / "import" / GOOGLE
        shutil.copytree(SAMPLES / GOOGLE, old)
        run_import(tmp_path / "import")
        new = tmp_path / "new" / GOOGLE
        new.parent.mkdir()
        old.rename(new)
        assert run_import(tmp_path / "new").messages_added == 0
        assert {row[0] for row in rows("SELECT full_path FROM exports")} == {str(new)}
        assert len(rows("SELECT 1 FROM exports")) == 3

        command = [str(old), str(new), "--data", str(data), "--apply"]
        assert update_paths.main(command) == 0
        paths = [path for (path,) in rows("SELECT source_path FROM media_items")]
        assert paths and all(path.startswith(str(new)) for path in paths)

    def test_a_part_that_fails_is_not_hidden(self, data, tmp_path, monkeypatch):
        shutil.copytree(SAMPLES / GOOGLE, tmp_path / "import" / GOOGLE)
        coordinator = ImportCoordinator(tmp_path / "import")
        write = coordinator.media_writer.write
        monkeypatch.setattr(coordinator.media_writer, "write", lambda *_: 1 / 0)
        log = coordinator.run()
        assert log.status == ImportStatus.FAILED and GOOGLE in log.error_message
        assert log.messages_added > 0  # The messages are there all the same
        monkeypatch.setattr(coordinator.media_writer, "write", write)
        assert coordinator.run().status == ImportStatus.COMPLETED


class TestSameFile:
    def test_in_several_albums(self, data, tmp_path):
        add_photos(tmp_path, "g", Trip={"a.jpg": b"1"}, Year={"a.jpg": b"1", "b.jpg": b"2"})
        log = run_import(tmp_path)
        assert (log.messages_added, log.messages_skipped) == (2, 1)
        found = rows("SELECT original_filename, albums FROM media_items ORDER BY 1")
        assert [(n, json.loads(a)) for n, a in found] == [
            ("a.jpg", ["Trip", "Year"]), ("b.jpg", ["Year"])
        ]

    def test_in_a_later_export(self, data, tmp_path):
        first = add_photos(tmp_path / "1", "g1", Trip={"a.jpg": b"1"})
        run_import(tmp_path / "1")
        shutil.rmtree(first)
        second = add_photos(tmp_path / "2", "g2", Trip={"a.jpg": b"1", "c.jpg": b"3"})
        log = run_import(tmp_path / "2")
        assert (log.messages_added, log.messages_skipped) == (1, 1)
        paths = [path for (path,) in rows("SELECT source_path FROM media_items")]
        assert all(path.startswith(str(second)) for path in paths)

    def test_unknown_time_is_filled_in_later(self, data, tmp_path):
        album = add_photos(tmp_path, "g", Trip={"a.jpg": b"1"}) / "Google Photos/Trip"
        run_import(tmp_path)
        (album / "a.jpg.supplemental-metadata.json").write_text(
            json.dumps({"title": "a.jpg", "photoTakenTime": {"timestamp": "1700000000"}})
        )
        run_import(tmp_path)
        assert rows("SELECT timestamp FROM media_items") == [("2023-11-14T22:13:20+00:00",)]

    def test_type_is_known_for_every_format(self, data, tmp_path):
        add_photos(tmp_path, "g", Trip={"a.HEIC": b"1", "b.dng": b"2", "c.mkv": b"3"})
        run_import(tmp_path)
        types = [t.split("/")[0] for (t,) in rows("SELECT mime_type FROM media_items ORDER BY original_filename")]
        assert types == ["image", "image", "video"]


class TestApi:
    @pytest.fixture
    def google(self, client, tmp_path):
        shutil.copytree(SAMPLES / GOOGLE, tmp_path / "import" / GOOGLE)
        run_import(tmp_path / "import")
        return client

    def test_gallery(self, google):
        stats = google.get("/api/media/gallery/stats").json()
        assert set(stats["by_platform"]) == set(PLATFORMS)
        assert sum(stats["by_platform"].values()) == sum(stats["by_type"].values())
        everything = google.get("/api/media/gallery").json()
        assert everything["total"] == stats["total"]
        for platform, count in stats["by_platform"].items():
            page = google.get("/api/media/gallery", params={"platform": platform}).json()
            assert page["total"] == count
            has_message = platform != "google_photos"
            assert all(bool(i["message_id"]) == has_message for i in page["items"])

    def test_item(self, google):
        page = google.get("/api/media/gallery?platform=google_photos").json()
        item = page["items"][0]
        assert item["albums"] and item["conversation_id"] is None and item["contact"] is None
        detail = google.get(f"/api/media/gallery/{item['id']}").json()
        assert detail == {**item, "message_context": []}
        assert google.get(item["media_url"]).status_code == 200
        for _ in range(2):  # Made once, and then stored
            thumbnail = google.get(item["thumbnail_url"])
            assert thumbnail.headers["content-type"] == "image/jpeg"
        assert rows("SELECT COUNT(*) FROM media_items WHERE thumbnail_data IS NOT NULL") == [(1,)]
        assert google.get("/api/media/gallery/unknown").status_code == 404

    def test_searching_for_people_leaves_them_out(self, google):
        page = google.get("/api/media/gallery", params={"search": "a"}).json()
        assert page["items"] and all(item["message_id"] for item in page["items"])
        assert google.get("/api/media/gallery?contact_id=x").json()["total"] == 0

    def test_dates(self, google):
        params = {"platform": "google_photos", "date_from": "2023-01-01", "date_to": "2023-12-31"}
        page = google.get("/api/media/gallery", params=params).json()
        assert page["items"]
        assert all(item["timestamp"].startswith("2023") for item in page["items"])

    def test_statistics(self, google):
        stats = google.get("/api/stats").json()
        (count,) = rows("SELECT COUNT(*) FROM media_items")[0]
        assert stats["media_by_platform"] == {"google_photos": count}
        assert set(stats["by_platform"]) == {"google_chat", "google_voice"}
