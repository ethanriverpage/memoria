"""Uploads that leave out what a fake Immich already has."""

import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from common.runs.remember import remember_uploaded
from common.runs.uploads import Uploader, upload_and_tag
from common.upload import memory, new_files
from common.upload.new_files import NewFileUploader
from tests.helpers.fake_immich import KEY, FakeImmich
from tests.helpers.media import animation, copy_with_details, picture, video

pytestmark = pytest.mark.skipif(
    not shutil.which("exiftool") or not shutil.which("ffmpeg"),
    reason="needs exiftool and ffmpeg",
)

ALBUM = "iMessage/phone"


class ListEvents:
    enabled = True

    def __init__(self):
        self.events = []

    def emit(self, type, **fields):
        self.events.append({"type": type, **fields})


@pytest.fixture
def immich(tmp_path, monkeypatch):
    with FakeImmich(tmp_path) as server:
        for name, value in server.environment().items():
            monkeypatch.setenv(name, value)
        yield server


@pytest.fixture
def upload(immich):
    """Upload a folder. Returns (status, new, already uploaded, in trash)."""

    def upload(path: Path, album: str = ALBUM):
        events = ListEvents()
        uploader = Uploader(events)
        uploader.new_files = NewFileUploader(immich.url, KEY)
        upload_and_tag(
            uploader,
            path=str(path),
            album=album,
            processor="iMessage",
            url=immich.url,
            key=KEY,
            concurrency=4,
            skip_hash=True,
            tag_platforms=True,
        )
        upload.events = events.events
        started, last = [
            e for e in events.events if e["type"] in ("upload_started", "upload_finished")
        ]
        assert (started["type"], last["type"]) == ("upload_started", "upload_finished")
        counts = [last.get(k) for k in ("new", "already_uploaded", "in_trash")]
        return (last["status"], *counts)

    upload.codes = lambda: [
        e["code"] for e in upload.events if e["type"] == "warning"
    ]
    return upload


def rows(table="uploads"):
    db = sqlite3.connect(memory.database_path())
    try:
        return db.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        db.close()


@pytest.fixture
def two_backups(tmp_path):
    """Two folders that share photo 1. Each also has a photo of its own."""
    first, second = tmp_path / "first", tmp_path / "second"
    copy_with_details(picture(first / "shared.jpg", 1), second / "same.jpg")
    picture(first / "only-first.jpg", 2)
    picture(second / "sub/only-second.jpg", 3)
    return first, second


def test_shared_photo_is_uploaded_once(immich, upload, two_backups):
    first, second = two_backups
    before = {p: p.read_bytes() for f in two_backups for p in f.rglob("*.jpg")}
    assert upload(first) == ("succeeded", 2, 0, 0)
    assert upload(second, "Google/x/photos") == ("succeeded", 1, 1, 0)
    assert immich.names() == ["only-first.jpg", "only-second.jpg", "shared.jpg"]
    shared = immich.find("shared.jpg")["id"]
    assert len(immich.album(ALBUM)) == len(immich.album("Google/x/photos")) == 2
    assert shared in immich.album(ALBUM) & immich.album("Google/x/photos")
    assert len(immich.tagged("iMessage")) == 2
    assert immich.tagged("Google") == immich.album("Google/x/photos")
    assert len(rows()) == 3 and rows("attempts") == []
    # Nothing is uploaded, changed or left behind after that
    commands = len(immich.commands)
    assert upload(second, "Google/x/photos") == ("succeeded", 0, 2, 0)
    assert len(immich.commands) == commands
    assert {p: p.read_bytes() for p in before} == before
    assert not any(Path(c[-1]).exists() for c in immich.commands)
    assert not any(r[0] in ("DELETE", "PATCH") for r in immich.requests)


def test_same_photo_twice_in_one_folder(immich, upload, two_backups):
    first, _ = two_backups
    copy_with_details(first / "shared.jpg", first / "again.jpg")
    assert upload(first) == ("succeeded", 2, 1, 0)
    assert len(immich.assets) == len(immich.album(ALBUM)) == 2


def test_nothing_private_is_stored(immich, upload, two_backups):
    upload(two_backups[0])
    stored = memory.database_path().read_bytes()
    for text in (KEY, "shared", "only-first", str(two_backups[0]), ALBUM):
        assert text.encode() not in stored


class TestRememberedAsset:
    @pytest.fixture(autouse=True)
    def first_upload(self, immich, upload, two_backups):
        assert upload(two_backups[0]) == ("succeeded", 2, 0, 0)
        self.asset = immich.find("shared.jpg")

    def test_in_the_trash(self, immich, upload, two_backups):
        self.asset["isTrashed"] = True
        assert upload(two_backups[1], "B/b") == ("succeeded", 1, 0, 1)
        assert self.asset["isTrashed"]
        assert len(immich.assets) == 3
        assert self.asset["id"] not in immich.album("B/b")
        assert self.asset["id"] not in immich.tagged("iMessage") - immich.album(ALBUM)

    def test_same_file_in_the_trash(self, immich, upload, two_backups):
        """The command line tool would put it into the album."""
        memory.database_path().unlink()
        self.asset["isTrashed"] = True
        assert upload(two_backups[0], "B/b") == ("succeeded", 0, 1, 1)
        assert self.asset["id"] not in immich.album("B/b")

    def test_gone(self, immich, upload, two_backups):
        del immich.assets[self.asset["id"]]
        immich.album(ALBUM).discard(self.asset["id"])
        assert upload(two_backups[1]) == ("succeeded", 2, 0, 0)
        assert immich.names() == ["only-first.jpg", "only-second.jpg", "same.jpg"]
        # Another copy is recognized by the new asset
        assert upload(two_backups[0]) == ("succeeded", 0, 2, 0)

    @pytest.mark.parametrize("answer", [500, 401, 403, "drop"])
    @pytest.mark.parametrize("path", ["/assets/bulk-upload-check", "/users/me"])
    def test_no_answer(self, immich, upload, two_backups, answer, path):
        immich.fail = lambda method, asked: answer if asked == path else None
        commands, assets = len(immich.commands), len(immich.assets)
        assert upload(two_backups[1]) == ("failed", None, None, None)
        assert (len(immich.commands), len(immich.assets)) == (commands, assets)
        assert upload.codes() == ["upload_check_failed"]
        immich.fail = lambda *_: None
        assert upload(two_backups[1]) == ("succeeded", 1, 1, 0)

    def test_unclear_answer(self, immich, upload, two_backups, monkeypatch):
        """A file that Immich leaves out of its answer is not a missing file."""
        answer = immich.answer

        def leave_one_out(method, path, body, headers):
            status, data = answer(method, path, body, headers)
            if path == "/assets/bulk-upload-check":
                data["results"].pop()
            return status, data

        monkeypatch.setattr(immich, "answer", leave_one_out)
        assert upload(two_backups[1])[0] == "failed"
        assert len(immich.assets) == 2

    def test_older_immich_does_not_mention_the_trash(self, immich, upload, two_backups, monkeypatch):
        answer = immich.answer

        def without_trash(method, path, body, headers):
            status, data = answer(method, path, body, headers)
            for result in data.get("results", []) if isinstance(data, dict) else []:
                result.pop("isTrashed", None)
            return status, data

        monkeypatch.setattr(immich, "answer", without_trash)
        self.asset["isTrashed"] = True
        assert upload(two_backups[1], "B/b") == ("succeeded", 1, 0, 1)

    def test_another_account_uploads_its_own(self, immich, upload, two_backups):
        immich.assets.clear()
        immich.albums.clear()
        immich.user = "somebody-else"
        assert upload(two_backups[1]) == ("succeeded", 2, 0, 0)


@pytest.mark.parametrize("name", ["a.gif", "a.bmp", "a.webm", "broken.jpg"])
def test_gifs_and_files_without_a_hash(immich, upload, tmp_path, name):
    first, second = tmp_path / "1", tmp_path / "2"
    first.mkdir()
    if name.endswith("gif"):
        animation(first / name, 1, 2)
        animation(second / "other.gif", 1, 3)
        copy_with_details(first / name, second / name)
    else:
        if name == "broken.jpg":
            (first / name).write_bytes(b"not a picture")
        else:
            (video if name == "a.webm" else picture)(first / name, 1)
        second.mkdir()
        shutil.copyfile(first / name, second / name)
        (second / f"other{Path(name).suffix}").write_bytes(b"something else")
    assert upload(first) == ("succeeded", 1, 0, 0)
    assert upload(second) == ("succeeded", 1, 1, 0)
    assert len(immich.assets) == 2


def test_uploads_what_it_can_not_hash(immich, upload, two_backups, monkeypatch):
    from common.upload import media_hash

    def fail(*_):
        raise RuntimeError("damaged")

    monkeypatch.setattr(media_hash, "_hash_media", fail)
    first, second = two_backups
    assert upload(first) == ("succeeded", 2, 0, 0)
    assert upload(second) == ("succeeded", 2, 0, 0)
    # Immich still recognizes the very same files
    assert upload(first) == ("succeeded", 0, 2, 0)
    assert rows() == []


def test_types_that_immich_does_not_take(immich, upload, two_backups):
    (two_backups[0] / "voice.caf").write_bytes(b"sound")
    assert upload(two_backups[0]) == ("succeeded", 2, 0, 0)
    assert upload.events[-1]["files"] == 3
    assert upload.events[-1]["unsupported"] == 1


class TestLivePhotos:
    ID = "0F1E2D3C-0000-4000-8000-ABCDEF012345"

    @pytest.fixture
    def live(self, tmp_path, immich):
        """Two copies of a Live Photo, and the parts of another edit of it."""

        immich.live_photos = True

        class Live:
            photo = picture(tmp_path / "1/IMG_1.jpg", 1, content_id=self.ID)
            video = video(tmp_path / "1/IMG_1.mov", 1, content_id=self.ID)

        copy_with_details(Live.photo, tmp_path / "2/IMG_1.jpg")
        copy_with_details(Live.video, tmp_path / "2/IMG_1.mov")
        Live.first, Live.second = tmp_path / "1", tmp_path / "2"
        return Live

    def pairs(self, immich):
        return {
            a["name"]: immich.assets[a["livePhotoVideoId"]]["name"]
            for a in immich.assets.values()
            if a["livePhotoVideoId"]
        }

    def test_both_known(self, immich, upload, live):
        assert upload(live.first) == ("succeeded", 2, 0, 0)
        assert self.pairs(immich) == {"IMG_1.jpg": "IMG_1.mov"}
        assert upload(live.second, "B/b") == ("succeeded", 0, 2, 0)
        # The hidden half is not in the album, where it would show up again
        assert immich.album("B/b") == {immich.find("IMG_1.jpg")["id"]}
        assert self.pairs(immich) == {"IMG_1.jpg": "IMG_1.mov"}

    def test_only_the_photo_is_new(self, immich, upload, live):
        upload(live.first)
        picture(live.second / "IMG_1.jpg", 5, content_id=self.ID)
        (live.second / "IMG_1.jpg").rename(live.second / "edited.jpg")
        assert upload(live.second, "B/b") == ("succeeded", 1, 1, 0)
        assert self.pairs(immich) == {"IMG_1.jpg": "IMG_1.mov", "edited.jpg": "IMG_1.mov"}
        assert immich.album("B/b") == {immich.find("edited.jpg")["id"]}

    def test_only_the_video_is_new(self, immich, upload, live):
        (live.first / "IMG_1.mov").unlink()
        assert upload(live.first) == ("succeeded", 1, 0, 0)
        assert upload(live.second, "B/b") == ("succeeded", 1, 1, 0)
        assert self.pairs(immich) == {"IMG_1.jpg": "IMG_1.mov"}
        assert immich.album("B/b") == {immich.find("IMG_1.jpg")["id"]}

    @pytest.mark.parametrize("video_known", [True, False])
    def test_photo_in_the_trash(self, immich, upload, live, video_known):
        """Immich would hide the video behind the photo in the trash."""
        if not video_known:
            (live.first / "IMG_1.mov").unlink()
        upload(live.first)
        immich.find("IMG_1.jpg")["isTrashed"] = True
        before = len(immich.assets)
        assert upload(live.second, "B/b") == ("succeeded", 0, 0, 2)
        assert len(immich.assets) == before

    def test_photo_in_another_folder(self, immich, upload, live):
        upload(live.first)
        (live.second / "IMG_1.jpg").unlink()
        picture(live.second / "other.jpg", 6)
        assert upload(live.second, "B/b") == ("succeeded", 1, 1, 0)
        assert immich.album("B/b") == {immich.find("other.jpg")["id"]}

    def test_video_without_its_photo(self, immich, upload, live):
        (live.first / "IMG_1.jpg").unlink()
        (live.second / "IMG_1.jpg").unlink()
        assert upload(live.first) == ("succeeded", 1, 0, 0)
        assert upload(live.second, "B/b") == ("succeeded", 0, 1, 0)
        assert len(immich.album("B/b")) == 1


class TestInterruptedUpload:
    @pytest.fixture
    def backups(self, tmp_path):
        first, second = tmp_path / "1", tmp_path / "2"
        for i in range(6):
            copy_with_details(picture(first / f"{i}.jpg", i), second / f"{i}.jpg")
        return first, second

    def test_fails_halfway(self, immich, upload, backups):
        """The command line tool exits with 0 even then."""
        immich.uploads_left = 4
        assert upload(backups[0]) == ("failed", 4, 0, 0)
        assert len(rows()) == 4 and len(rows("attempts")) == 2
        # What arrived is in the album already
        assert len(immich.album(ALBUM)) == 4
        immich.uploads_left = None
        assert upload(backups[0]) == ("succeeded", 2, 4, 0)
        assert len(immich.assets) == len(immich.album(ALBUM)) == 6
        assert rows("attempts") == []

    def test_no_answer_after_the_upload(self, immich, upload, backups):
        """Nothing is remembered as uploaded, but nothing is uploaded twice either."""

        def fail(method, path):
            if path == "/assets/bulk-upload-check" and immich.assets:
                return 500

        immich.fail = fail
        assert upload(backups[0])[0] == "failed"
        assert rows() == [] and len(rows("attempts")) == 6
        immich.fail = lambda *_: None
        # Even if another backup comes next
        assert upload(backups[1]) == ("succeeded", 0, 6, 0)
        assert len(immich.assets) == 6 and len(rows()) == 6

    def test_stopped(self, immich, upload, backups, monkeypatch):
        send = new_files.NewFileUploader._send

        def stop(self, *args):
            immich.uploads_left = 3
            real = self._client.find_by_checksum
            self._client.find_by_checksum = lambda _: (_ for _ in ()).throw(KeyboardInterrupt)
            try:
                return send(self, *args)
            finally:
                self._client.find_by_checksum = real

        with monkeypatch.context() as patch:
            patch.setattr(new_files.NewFileUploader, "_send", stop)
            with pytest.raises(KeyboardInterrupt):
                upload(backups[0])
        immich.uploads_left = None
        assert not any(Path(c[-1]).exists() for c in immich.commands)
        assert upload(backups[1]) == ("succeeded", 3, 3, 0)
        assert len(immich.assets) == 6

    def test_error_of_the_command(self, immich, upload, backups, monkeypatch):
        monkeypatch.setattr("common.runs.uploads.immich_upload", lambda **_: 3)
        assert upload(backups[0]) == ("failed", 0, 0, 0)


def test_broken_memory_uploads_nothing(immich, upload, two_backups):
    memory.database_path().write_text("not a database" * 100)
    assert upload(two_backups[0])[0] == "failed"
    assert upload.codes() == ["upload_memory_failed"]
    assert immich.assets == {}


def test_copies_files_if_links_are_impossible(immich, upload, two_backups, monkeypatch):
    def fail(*_):
        raise OSError("not supported")

    monkeypatch.setattr(os, "symlink", fail)
    monkeypatch.setattr(os, "link", fail)
    assert upload(two_backups[0]) == ("succeeded", 2, 0, 0)


def test_ignored_files_stay_out(immich, upload, two_backups):
    """The real tool may use only the last of several --ignore options."""
    picture(two_backups[0] / "issues/failed-processing/bad.jpg", 8)
    picture(two_backups[0] / "sub/needs_matching/bad.jpg", 9)
    assert upload(two_backups[0]) == ("succeeded", 2, 0, 0)
    assert "bad.jpg" not in immich.names()


class TestRememberUploaded:
    @pytest.fixture
    def remember(self, immich):
        def remember(path):
            result = remember_uploaded(path, immich.url, KEY, 4, ListEvents())
            return result.reason or result.succeeded

        return remember

    @pytest.fixture
    def by_hand(self, immich, two_backups):
        """Files that got into Immich without memoria."""
        paths = [two_backups[0] / "shared.jpg", two_backups[0] / "issues/bad.jpg"]
        picture(paths[1], 7)
        for path in paths:
            immich.upload(path.name, path.read_bytes())
        copy_with_details(paths[1], two_backups[1] / "bad.jpg")
        return two_backups

    def test_learns_and_changes_nothing(self, immich, upload, remember, by_hand):
        assert remember(by_hand[0].parent) == 2
        assert immich.writes() == [] and immich.commands == []
        assert len(rows()) == 2
        assert all(row[5] is None for row in rows())  # The time isn't known
        assert remember(by_hand[0].parent) == 2
        assert len(rows()) == 2
        assert upload(by_hand[1]) == ("succeeded", 1, 2, 0)

    def test_remembers_what_is_in_the_trash(self, immich, upload, remember, by_hand):
        immich.find("shared.jpg")["isTrashed"] = True
        assert remember(by_hand[0]) == 2
        assert upload(by_hand[1]) == ("succeeded", 1, 1, 1)

    def test_interrupted(self, immich, remember, by_hand, monkeypatch):
        monkeypatch.setattr("common.upload.new_files.CHECK_BATCH_SIZE", 1)
        asked = []

        def fail(method, path):
            if path == "/assets/bulk-upload-check":
                asked.append(path)
                return 500 if len(asked) == 2 else None

        immich.fail = fail
        assert remember(by_hand[0]) == "immich_unavailable"
        assert len(rows()) == 1
        assert remember(by_hand[0]) == 2
        assert len(rows()) == 2

    def test_missing_folder(self, remember, tmp_path):
        assert remember(tmp_path / "nothing") == "input_not_found"
