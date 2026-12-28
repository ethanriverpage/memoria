"""Checks of processed output against a fake Immich."""

import copy
import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
import requests

from common.runs.check import check_uploaded
from common.runs.uploads import Uploader, upload_and_tag
from common.upload import immich_api, media_hash, memory
from common.upload.new_files import NewFileUploader
from tests.helpers.fake_immich import KEY, FakeImmich
from tests.helpers.media import copy_with_details, picture, video

pytestmark = pytest.mark.skipif(
    not shutil.which("exiftool") or not shutil.which("ffmpeg"),
    reason="needs exiftool and ffmpeg",
)

PHONE, TABLET = "iMessage/phone", "iMessage/tablet"
READS = {("POST", "/assets/bulk-upload-check"), ("POST", "/search/metadata")}
NOTHING = dict.fromkeys(
    ("found", "missing", "in_trash", "unsupported", "unreadable", "not_in_album", "album_unknown"), 0
)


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
    """Upload an album of an output."""

    def upload(output: Path, album: str, skip_uploaded: bool = True):
        uploader = Uploader(ListEvents())
        uploader.new_files = NewFileUploader(immich.url, KEY) if skip_uploaded else None
        assert upload_and_tag(
            uploader,
            path=str(output / album / "messages"),
            album=album,
            processor="iMessage",
            url=immich.url,
            key=KEY,
            concurrency=4,
            skip_hash=True,
            tag_platforms=False,
        ) in (None, True)

    return upload


def snapshot(folder: Path) -> dict:
    """Everything about the files in a folder, except the notes of the fake server."""
    return {
        p: (p.lstat().st_mtime_ns, p.lstat().st_mode, p.read_bytes() if p.is_file() else None)
        for p in folder.rglob("*")
        if os.access(p, os.R_OK) and "immich-" not in str(p)
    }


@pytest.fixture
def check(immich, tmp_path, monkeypatch):
    """Check a folder, and prove that nothing was changed."""
    sent = []
    real = requests.request

    def request(method, url, **kwargs):
        sent.append((method, url.partition("/api")[2]))
        return real(method, url, **kwargs)

    monkeypatch.setattr(immich_api.requests, "request", request)

    def check(path: Path, key: str = KEY):
        parts = (immich.assets, immich.albums, immich.tags)
        server, files = copy.deepcopy(parts), snapshot(tmp_path)
        commands = len(immich.commands)
        sent.clear()
        immich.requests.clear()
        events = ListEvents()
        result = check_uploaded(path, immich.url, key, 4, events)

        assert [r for r in sent if r[0] != "GET" and r not in READS] == []
        assert immich.writes() == []
        assert len(immich.commands) == commands
        assert (immich.assets, immich.albums, immich.tags) == server
        assert snapshot(tmp_path) == files
        check.events = events.events
        check.checked = [e for e in events.events if e["type"] == "output_checked"]
        return result

    return check


def expect(check, status, reason=None, **counts):
    (event,) = check.checked
    known = {k: v for k, v in event.items() if k in NOTHING}
    assert (event["status"], event["reason"]) == (status, reason)
    assert known == NOTHING | counts


def expect_unchecked(check, reason):
    """No numbers, so that nobody can take them for missing files."""
    (event,) = check.checked
    assert set(event) == {"type", "output", "status", "reason"}
    assert (event["status"], event["reason"]) == ("unchecked", reason)


@pytest.fixture
def phone(tmp_path):
    """An output with three photos, and files that uploads leave out."""
    folder = tmp_path / "phone" / PHONE / "messages"
    for i in range(3):
        picture(folder / f"{i}.jpg", i)
    picture(folder / "issues/failed-processing/a.jpg", 90)
    picture(folder / "needs_matching/b.jpg", 91)
    (folder / ".hidden.jpg").write_bytes(b"hidden")
    return tmp_path / "phone"


@pytest.fixture
def tablet(tmp_path, phone):
    """Another backup with the same photos in other files."""
    for i in range(3):
        name = f"messages/{i}.jpg"
        copy_with_details(phone / PHONE / name, tmp_path / "tablet" / TABLET / name)
    return tmp_path / "tablet"


@pytest.mark.parametrize("new_albums", [False, True])
def test_everything_is_there(immich, upload, check, phone, new_albums):
    immich.new_albums = new_albums
    upload(phone, PHONE)
    result = check(phone)
    assert result.ok and result.succeeded == 3
    expect(check, "complete", found=3)
    assert check.checked[0]["files"] == 3


def test_nothing_was_uploaded(check, phone):
    result = check(phone)
    assert not result.ok
    assert (result.failed, result.reason) == (3, None)
    expect(check, "missing", missing=3)


def test_every_result_at_once(immich, upload, check, phone):
    messages = phone / PHONE / "messages"
    picture(messages / "3.jpg", 3)
    picture(messages / "4.jpg", 4)
    upload(phone, PHONE)
    immich.remove("0.jpg")
    immich.find("1.jpg")["isTrashed"] = True
    immich.album(PHONE).discard(immich.find("2.jpg")["id"])
    (messages / "voice.caf").write_bytes(b"sound")
    (messages / "3.jpg").chmod(0)
    try:
        result = check(phone)
    finally:
        (messages / "3.jpg").chmod(0o600)
    assert result.failed == 2
    expect(
        check,
        *("missing", "files_unreadable"),
        **dict(found=2, missing=1, in_trash=1, unsupported=1, unreadable=1, not_in_album=1),
    )


def test_only_in_the_trash_or_unsupported(immich, upload, check, phone):
    upload(phone, PHONE)
    for asset in immich.assets.values():
        asset["isTrashed"] = True
    (phone / PHONE / "messages/voice.caf").write_bytes(b"sound")
    assert check(phone).ok
    expect(check, "complete", in_trash=3, unsupported=1)


def test_a_folder_that_can_not_be_read(upload, check, phone):
    upload(phone, PHONE)
    closed = phone / PHONE / "messages/more"
    picture(closed / "x.jpg", 50)
    closed.chmod(0)
    try:
        assert not check(phone).ok
    finally:
        closed.chmod(0o700)
    expect(check, "unchecked", "files_unreadable", found=3, unreadable=1)


class TestSkippedFiles:
    @pytest.fixture(autouse=True)
    def skipped(self, immich, upload, phone, tablet):
        upload(phone, PHONE)
        upload(tablet, TABLET)
        assert len(immich.assets) == 3

    def test_found_through_the_database(self, check, tablet):
        assert check(tablet).ok
        expect(check, "complete", found=3)

    def test_asset_is_gone(self, immich, check, tablet):
        immich.remove("1.jpg")
        assert not check(tablet).ok
        expect(check, "missing", found=2, missing=1)

    def test_asset_is_in_the_trash(self, immich, check, tablet):
        immich.find("1.jpg")["isTrashed"] = True
        assert check(tablet).ok
        expect(check, "complete", found=2, in_trash=1)

    def test_not_in_the_album(self, immich, check, tablet):
        immich.album(TABLET).clear()
        assert check(tablet).ok
        expect(check, "complete", found=3, not_in_album=3)

    def test_without_the_database(self, check, tablet):
        """It isn't created either. check() looks."""
        memory.database_path().unlink()
        assert not check(tablet).ok
        expect(check, "missing", missing=3)

    @pytest.mark.parametrize("content", [b"not a database at all" * 99, b""])
    def test_damaged_database(self, check, tablet, content):
        memory.database_path().write_bytes(content)
        assert check(tablet).reason == "memory_unavailable"
        expect_unchecked(check, "memory_unavailable")

    def test_unreadable_media(self, check, tablet, monkeypatch):
        """Without a hash, nobody can say whether the file was skipped."""
        monkeypatch.setattr(media_hash, "_run_exiftool", lambda files: {})
        assert not check(tablet).ok
        expect(check, "unchecked", "files_unreadable", unreadable=3)

    def test_during_an_upload(self, immich, check, tablet):
        """An upload holds the lock for hours, which doesn't matter for reading."""
        account = memory.UploadMemory(memory.database_path(), "x", immich.user)
        try:
            with account.exclusive():
                assert check(tablet).ok
        finally:
            account.close()

    def test_read_only_database_refuses_changes(self, immich):
        opened = memory.UploadMemory.open_read_only(
            memory.database_path(), "x", immich.user
        )
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            opened.start_uploading([("a", "b")])
        opened.close()


class TestLivePhotos:
    ID = "0F1E2D3C-0000-4000-8000-ABCDEF012345"

    @pytest.fixture(autouse=True)
    def live(self, immich, tmp_path):
        immich.live_photos = True
        first = tmp_path / "phone" / PHONE / "messages"
        second = tmp_path / "tablet" / TABLET / "messages"
        for source in (
            picture(first / "IMG_1.jpg", 1, content_id=self.ID),
            video(first / "IMG_1.mov", 1, content_id=self.ID),
        ):
            copy_with_details(source, second / source.name)
        self.phone, self.tablet = tmp_path / "phone", tmp_path / "tablet"

    @pytest.mark.parametrize("new_albums", [False, True])
    @pytest.mark.parametrize("skip_uploaded", [False, True])
    def test_hidden_video_counts_as_found(
        self, immich, upload, check, new_albums, skip_uploaded
    ):
        immich.new_albums = new_albums
        upload(self.phone, PHONE, skip_uploaded)
        assert immich.find("IMG_1.mov")["visibility"] == "hidden"
        assert check(self.phone).ok
        expect(check, "complete", found=2)

    def test_both_halves_skipped(self, upload, check):
        upload(self.phone, PHONE)
        upload(self.tablet, TABLET)
        assert check(self.tablet).ok
        expect(check, "complete", found=2)

    def test_photo_is_not_in_the_album(self, immich, upload, check):
        upload(self.phone, PHONE)
        immich.album(PHONE).clear()
        assert check(self.phone).ok
        expect(check, "complete", found=2, not_in_album=1)

    def test_video_that_was_held_back(self, immich, upload, check):
        """Its photo is in the trash, so an upload leaves the video out for good."""
        (self.phone / PHONE / "messages/IMG_1.mov").unlink()
        upload(self.phone, PHONE)
        immich.find("IMG_1.jpg")["isTrashed"] = True
        upload(self.tablet, TABLET)
        assert immich.names() == ["IMG_1.jpg"]
        assert check(self.tablet).ok
        expect(check, "complete", in_trash=2)

    def test_missing_video(self, immich, upload, check):
        upload(self.phone, PHONE)
        immich.remove("IMG_1.mov")
        assert not check(self.phone).ok
        expect(check, "missing", found=1, missing=1)


class TestNoAnswer:
    """None of this may look like missing files."""

    @pytest.fixture(autouse=True)
    def uploaded(self, upload, phone, tablet):
        upload(phone, PHONE)
        upload(tablet, TABLET)

    @pytest.mark.parametrize(
        "answer, reason",
        [
            (401, "immich_auth_failed"),
            (403, "immich_auth_failed"),
            (500, "immich_unavailable"),
            (404, "immich_unavailable"),
            ("drop", "immich_unavailable"),
        ],
    )
    @pytest.mark.parametrize(
        "path",
        ["/server/media-types", "/assets/bulk-upload-check", "/users/me", "/albums"],
    )
    def test_failed_request(self, immich, check, tablet, path, answer, reason):
        immich.fail = lambda method, asked: answer if asked == path else None
        assert check(tablet).reason == reason
        expect_unchecked(check, reason)

    def test_refused_key(self, check, tablet):
        assert check(tablet, key="wrong").reason == "immich_auth_failed"
        expect_unchecked(check, "immich_auth_failed")

    @pytest.mark.parametrize("path", ["/assets/bulk-upload-check", "/albums"])
    def test_timeout(self, immich, check, tablet, path, monkeypatch):
        passed_on = immich_api.requests.request

        def request(method, url, **kwargs):
            return passed_on(method, url, **kwargs | {"timeout": 0.3})

        monkeypatch.setattr(immich_api.requests, "request", request)
        immich.fail = lambda method, asked: time.sleep(1) if asked == path else None
        check(tablet)
        expect_unchecked(check, "immich_unavailable")

    @pytest.mark.parametrize("change", ["short", "unclear", "nonsense"])
    def test_partial_answer(self, immich, check, tablet, monkeypatch, change):
        answer = immich.answer

        def partial(method, path, body, headers):
            status, data = answer(method, path, body, headers)
            if path == "/assets/bulk-upload-check":
                if change == "short":
                    data["results"].pop()
                elif change == "unclear":
                    data["results"][0] = {"id": data["results"][0]["id"], "action": "?"}
                else:
                    data = ["?"]
            return status, data

        monkeypatch.setattr(immich, "answer", partial)
        assert not check(tablet).ok
        expect_unchecked(check, "immich_unavailable")

    def test_second_batch_fails(self, immich, check, phone, monkeypatch):
        monkeypatch.setattr("common.upload.new_files.CHECK_BATCH_SIZE", 2)
        asked = []

        def fail(method, path):
            if path == "/assets/bulk-upload-check":
                asked.append(path)
                return 500 if len(asked) == 2 else None

        immich.fail = fail
        check(phone)
        assert len(asked) == 2
        expect_unchecked(check, "immich_unavailable")

    def test_album_list_is_cut_off(self, immich, check, tablet):
        immich.new_albums = True
        immich.fail = lambda method, path: 500 if path == "/search/metadata" else None
        check(tablet)
        expect_unchecked(check, "immich_unavailable")


def test_several_outputs(tmp_path, upload, check, phone, tablet):
    (tmp_path / "all").mkdir()
    phone.rename(tmp_path / "all/phone")
    tablet.rename(tmp_path / "all/tablet")
    (tmp_path / "all/notes").mkdir()
    upload(tmp_path / "all/phone", PHONE)
    memory.database_path().unlink()
    result = check(tmp_path / "all")
    assert (result.succeeded, result.failed) == (3, 3)
    found = [(e["output"], e["status"]) for e in check.checked]
    assert found == [("phone", "complete"), ("tablet", "missing")]


def test_exports_that_were_combined(tmp_path, immich, check, phone):
    """The folder doesn't say which album they went to, so that isn't guessed."""
    (tmp_path / "out").mkdir()
    phone.rename(tmp_path / "out/imessage_consolidated")
    for photo in (tmp_path / "out").rglob("messages/?.jpg"):
        immich.upload(photo.name, photo.read_bytes())
    assert check(tmp_path / "out").ok
    expect(check, "complete", found=3, album_unknown=3)


@pytest.mark.parametrize(
    "make, reason",
    [
        (lambda path: None, "input_not_found"),
        (lambda path: path.mkdir(), "nothing_to_check"),
        (lambda path: (path / PHONE / "messages").mkdir(parents=True), "nothing_to_check"),
    ],
)
def test_nothing_there(tmp_path, check, make, reason):
    make(tmp_path / "out")
    result = check(tmp_path / "out")
    assert (result.ok, result.reason) == (False, reason)


def test_events_have_no_file_names(check, phone):
    check(phone)
    assert ".jpg" not in str(check.events)
    assert [e["done"] for e in check.events if e["type"] == "progress"]
