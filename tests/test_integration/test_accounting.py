"""Nothing in an export may get lost without a word."""

import json
import os
import shutil
import zipfile
from collections import Counter
from pathlib import Path

import pytest

from common.failures import accounting
from common.failures.outcomes import recording
from common.runs.events import NullEvents
from common.runs.exports import process_single_export
from common.runs.options import RunOptions
from processors.google_photos.processor import GooglePhotosProcessor
from processors.registry import ProcessorRegistry
from tests.helpers.cli_runs import run
from tests.helpers.media import picture
from tests.helpers.sample_exports import copy_sample_exports
from tests.helpers.snapchat_zips import add, make_export

GOOGLE = "google-alexrivera-20251007"
MAC = "imessage-mac-20251202"
UNACCOUNTED = "Not accounted for"
UNSUPPORTED = "Unsupported file type"

needs_exiftool = pytest.mark.skipif(
    shutil.which("exiftool") is None, reason="needs exiftool"
)
pytestmark = [pytest.mark.integration, needs_exiftool]


def reports(out: Path):
    return {p: json.loads(p.read_text()) for p in out.rglob("failure-report*.json")}


def entries(out: Path, *sections: str):
    """Return {file name: reason} of entries, by default of all with a file."""
    found = {}
    for path, report in reports(out).items():
        report = {**report, **report["failed_matching"]}
        for section in sections or (
            "orphaned_media",
            "failed_copies",
            "not_accounted_for",
        ):
            for entry in report.get(section, []):
                name = Path(entry["file_path"]).name
                assert name not in found, "reported twice"
                found[name] = entry["reason"]
                stored = entry["context"].get("copied_to")
                if stored:
                    assert (path.parent.parent / stored).is_file()
    return found


def checked(events):
    return [e for e in events if e["type"] == "export_checked"]


def bmff(path: Path, brand: bytes, seed: int) -> Path:
    """A file with the header of a video, and content of its own."""
    path.parent.mkdir(parents=True, exist_ok=True)
    head = b"\0\0\0\x18ftyp" + brand + b"\0\0\0\0" + brand + b"isom"
    path.write_bytes(head + bytes([seed]) * 200)
    return path


@pytest.fixture
def google(tmp_path):
    """An export of Google where only a few photos are left."""
    export = copy_sample_exports(tmp_path / "in", [GOOGLE]) / GOOGLE
    photos = export / "Google Photos"
    for album in photos.iterdir():
        if album.is_dir() and album.name != "Concerts":
            shutil.rmtree(album)
    return export


def test_every_cause_of_a_lost_file_is_found(tmp_path, google):
    chat = google / "Google Chat/Groups"
    photos = google / "Google Photos"
    picture(chat / "DM nomessages/no-messages.jpg", 1)
    picture(chat / "DM broken/broken.jpg", 2)
    (chat / "DM broken/messages.json").write_text("{ not json")
    picture(chat / "DM plain/no-attachment.jpg", 3)
    message = {"creator": {"name": "A"}, "text": "SECRET", "topic_id": "t"}
    message["created_date"] = "Monday, January 1, 2024 at 1:00:00 PM UTC"
    (chat / "DM plain/messages.json").write_text(json.dumps({"messages": [message]}))
    (chat / "DM plain/group_info.json").write_text('{"members": []}')
    picture(chat / "Other folder/other-name.jpg", 4)
    picture(photos / "Concerts/Folder in it/nested.jpg", 5)
    picture(photos / "next-to-albums.jpg", 6)
    raw = photos / "Concerts/camera.cr2"
    raw.write_bytes(b"II*\0" + b"raw" * 50)
    bmff(photos / "Concerts/with-details.3gp", b"3gp4", 7)
    (photos / "Concerts/with-details.3gp.json").write_text(
        json.dumps(
            {"title": "with-details.3gp", "photoTakenTime": {"timestamp": "1600000000"}}
        )
    )
    bmff(google / "Voice/Calls/Sam - Text - 2020-01-01T00_00_00Z-1.3gp", b"3gp4", 8)
    (google / "Voice/Calls/voicemail.amr").write_bytes(b"#!AMR\n" + b"\1" * 60)
    # No extension at all
    picture(tmp_path / "x.jpg", 9).rename(google / "Google Photos/Concerts/IMG_0001")
    # Neither of these is worth a word, but they are counted
    picture(photos / "Concerts/@eaDir/IMG.jpg/SYNOFILE_THUMB_M.jpg", 10)
    picture(photos / "Concerts/._IMG_0001.jpg", 11)
    # A copy of a photo that is processed
    source = photos / "Concerts/IMG_0011.JPG"
    shutil.copy(source, photos / "copy.jpg")

    code, events, raw_events, output = run(tmp_path, str(google))
    assert code == 0, output[-3000:]
    out = tmp_path / "out"
    found = entries(out)
    lost = {
        "no-messages.jpg",
        "broken.jpg",
        "no-attachment.jpg",
        "other-name.jpg",
        "nested.jpg",
        "next-to-albums.jpg",
    }
    assert lost <= {name for name in found if found[name] != UNSUPPORTED}
    unsupported = {name for name, reason in found.items() if reason == UNSUPPORTED}
    assert unsupported == {
        "camera.cr2",
        "with-details.3gp",
        "Sam - Text - 2020-01-01T00_00_00Z-1.3gp",
        "voicemail.amr",
        "IMG_0001",
    }
    assert "copy.jpg" not in found
    # It is there, so nothing says that it is missing
    missing = [
        entry
        for report in reports(out).values()
        for entry in report["failed_matching"]["orphaned_metadata"]
    ]
    assert not [entry for entry in missing if "with-details" in json.dumps(entry)]

    (check,) = checked(events)
    assert check["status"] == "complete"
    assert check["left_out"] == {"hidden": 1, "thumbnail": 1}
    (report,) = [r for r in reports(out).values() if "not_accounted_for" in r]
    assert check["unaccounted"] == len(report["not_accounted_for"])
    assert "SECRET" not in json.dumps(report) + raw_events

    # A second run adds nothing
    def stored():
        return Counter(
            p.name for p in out.rglob("*") if p.is_file() and "issues" in p.parts
        )

    before = stored()
    code, _, _, output = run(tmp_path, str(google))
    assert code == 0, output[-3000:]
    assert stored() == before


def test_imessage_audio_that_no_message_refers_to(tmp_path):
    export = copy_sample_exports(tmp_path / "in", [MAC]) / MAC
    folder = export / "Attachments/00/00"
    folder.mkdir(parents=True)
    (folder / "voice.caf").write_bytes(b"caff\0\1\0\0" + b"\2" * 90)
    bmff(folder / "video.3gp", b"3gp4", 1)
    code, events, _, output = run(tmp_path, str(export))
    assert code == 0, output[-3000:]
    found = entries(tmp_path / "out")
    assert found["voice.caf"] == "Media file not referenced in iMessage database"
    assert found["video.3gp"] == UNSUPPORTED
    assert checked(events)[0]["unaccounted"] == 1


@pytest.mark.parametrize("mode", ["phased", "parallel"])
def test_two_exports_with_the_same_photos(tmp_path, mode):
    exports = tmp_path / "in"
    copy_sample_exports(exports, [GOOGLE])
    first = exports / GOOGLE
    for part in ("Google Chat", "Voice", "Profile"):
        shutil.rmtree(first / part)
    for album in (first / "Google Photos").iterdir():
        if album.is_dir() and album.name != "Concerts":
            shutil.rmtree(album)
    second = exports / "google-alexrivera-20260101"
    shutil.copytree(first, second)
    picture(first / "Google Photos/first.jpg", 1)
    picture(second / "Google Photos/second.jpg", 2)
    args = ["--originals", str(exports)] + (
        ["--parallel"] if mode == "parallel" else []
    )
    code, events, _, output = run(
        tmp_path, *args, CROSS_PROCESSOR_DEDUP="true", DEDUP_ENABLED="true"
    )
    assert code == 0, output[-3000:]
    # Both have a report of their own, and the duplicates are in neither
    found = entries(tmp_path / "out", "not_accounted_for")
    assert found == {"first.jpg": UNACCOUNTED, "second.jpg": UNACCOUNTED}
    assert sorted(e["exports"][0] for e in checked(events)) == [GOOGLE, second.name]


def test_samples_are_all_accounted_for(tmp_path):
    exports = copy_sample_exports(tmp_path / "in")
    code, events, _, output = run(tmp_path, "--originals", str(exports))
    assert code == 0, output[-3000:]
    checks = checked(events)
    assert sum(len(e["exports"]) for e in checks) == 9
    for check in checks:
        assert (check["status"], check["unaccounted"]) == ("complete", 0)
    # Such reports would say that there is something to see
    assert not list((tmp_path / "out").rglob("failure-report__check_*"))


def test_media_in_snapchat_zips_that_nothing_reads(tmp_path):
    export = make_export(tmp_path / "in/snapchat-me-20250101")
    photo = picture(tmp_path / "x.jpg", 1).read_bytes()
    with zipfile.ZipFile(export / "mydata~1-3.zip", "w") as archive:
        add(archive, "new_folder/new.jpg", photo)
        add(archive, "../top.jpg", photo + b"1")
        add(archive, "no-folder.jpg", photo + b"2")
        add(archive, "new_folder/page.html", b"text")
    code, events, _, output = run(tmp_path, str(export))
    assert code == 0, output[-3000:]
    names = {"new.jpg", "top.jpg", "no-folder.jpg"}
    assert entries(tmp_path / "out", "not_accounted_for").keys() == names
    assert checked(events)[0]["status"] == "complete"
    # What was unpacked for this is gone, and nothing was written next to it
    assert not [p for p in (tmp_path / "pre").rglob("*.jpg")]
    assert not list(tmp_path.glob("*/top.jpg"))


def test_discord_channel_that_cannot_be_read(tmp_path):
    name = "discord-alexrivera-20251204"
    export = copy_sample_exports(tmp_path / "in", [name]) / name
    broken, missing = sorted((export / "Messages").glob("c*"))[:2]
    (broken / "messages.json").write_text("{ SECRET")
    (missing / "messages.json").unlink()
    code, _, _, output = run(tmp_path, str(export))
    assert code == 0, output[-3000:]
    failures = [
        failure["context"]["channel"]
        for report in reports(tmp_path / "out").values()
        for failure in report["export_failures"]
        if failure["reason"] == "channel_unreadable"
    ]
    assert sorted(failures) == [broken.name, missing.name]


class TestInProcess:
    """Faults that need a patch."""

    @pytest.fixture(autouse=True)
    def settings(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PREPROCESSING_DIR", str(tmp_path / "pre"))
        monkeypatch.setenv("DEDUP_PREPROCESSING_CACHE_DIR", str(tmp_path / "pre"))

    @pytest.fixture
    def photos(self, tmp_path):
        folder = tmp_path / "in/google-me-20250101/Google Photos/Trip"
        for number in range(3):
            photo = picture(folder / f"{number}.jpg", number)
            details = {
                "title": photo.name,
                "photoTakenTime": {"timestamp": "1600000000"},
            }
            photo.with_name(f"{photo.name}.json").write_text(json.dumps(details))
        return folder

    def process(self, tmp_path, photos):
        registry = ProcessorRegistry()
        registry.register(GooglePhotosProcessor)
        options = RunOptions(output=str(tmp_path / "out"), skip_upload=True)
        return process_single_export(
            photos.parents[1],
            registry,
            options,
            immich_enabled=False,
            immich_url=None,
            immich_key=None,
            immich_concurrency=1,
            immich_skip_hash=False,
            temp_dir=str(tmp_path / "temp"),
            events=NullEvents(),
        )

    def fail_to_copy(self, monkeypatch, *names):
        import common.files.utils as utils

        copy = utils._copy

        def fail(source, *args, **kwargs):
            if str(source).endswith(names):
                raise OSError(5, "Input/output error")
            return copy(source, *args, **kwargs)

        monkeypatch.setattr(utils, "_copy", fail)

    def test_a_copy_fails(self, tmp_path, photos, monkeypatch):
        self.fail_to_copy(monkeypatch, "Trip/1.jpg")
        self.process(tmp_path, photos)
        assert entries(tmp_path / "out") == {"1.jpg": "copy_failed"}

    def test_a_copy_fails_but_the_same_photo_is_there_again(
        self, tmp_path, photos, monkeypatch
    ):
        for suffix in (".jpg", ".jpg.json"):
            shutil.copy(photos / f"1{suffix}", photos / f"9{suffix}")
        self.fail_to_copy(monkeypatch, "Trip/1.jpg")
        self.process(tmp_path, photos)
        assert entries(tmp_path / "out") == {}
        assert len([*(tmp_path / "out").rglob("*.jpg")]) == 3

    def test_a_file_disappears_after_preprocessing(self, tmp_path, photos, monkeypatch):
        load = GooglePhotosProcessor.load_metadata

        def lose(*args, **kwargs):
            found = load(*args, **kwargs)
            (photos / "2.jpg").unlink(missing_ok=True)
            return found

        monkeypatch.setattr(GooglePhotosProcessor, "load_metadata", lose)
        self.process(tmp_path, photos)
        assert entries(tmp_path / "out") == {"2.jpg": "source_missing"}

    def test_a_crash_near_the_end_keeps_the_reports(
        self, tmp_path, photos, monkeypatch
    ):
        self.fail_to_copy(monkeypatch, "Trip/1.jpg")

        def crash(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(GooglePhotosProcessor, "finalize_files", crash)
        picture(photos.parent / "lost.jpg", 9)
        self.process(tmp_path, photos)
        # Without a copy, as it could be the whole export
        lost = entries(tmp_path / "out", "not_accounted_for")
        assert lost["lost.jpg"] == UNACCOUNTED
        assert not list((tmp_path / "out").rglob("not-accounted-for"))
        assert entries(tmp_path / "out", "failed_copies") == {"1.jpg": "copy_failed"}

    @pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
    def test_a_folder_that_cannot_be_listed_is_never_clean(self, tmp_path):
        locked = tmp_path / "google-me-1/locked"
        picture(locked / "a.jpg", 1)
        locked.chmod(0)
        try:
            check = accounting.ExportCheck(
                tmp_path / "out", "google-me-1", "Google", locked.parent
            )
            with recording() as outcomes:
                check.look_at(locked.parent, outcomes)
            result = check.finish()
        finally:
            locked.chmod(0o755)
        assert (result.unaccounted, result.unreadable_folders) == (0, 1)
        (report,) = reports(tmp_path / "out").values()
        (failure,) = report["export_failures"]
        assert failure["context"] == {"folder": "locked"}


def test_pictures_of_discord_chat_exporter_that_nobody_sent(tmp_path):
    """It saves avatars and so on next to the photos. Only photos can be lost."""
    export = tmp_path / "in/discord-alexrivera-20261229"
    files = export / "chat.json_Files"
    names = ("sent", "again", "lost", "avatar", "server", "emoji", "sticker", "preview")
    for color, name in enumerate(names, 1):
        picture(files / f"{name}.png", color)
    shutil.copy(files / "avatar.png", files / "avatar-of-another-chat.png")

    def path(name):
        return f"chat.json_Files/{name}.png"

    person = {"id": "5", "name": "blake", "avatarUrl": path("avatar")}
    emoji = {"name": "x", "imageUrl": path("emoji")}

    def message(id, **fields):
        sent = {"id": id, "timestamp": "2024-03-01T20:30:00+00:00", "content": "SECRET"}
        return {**sent, "author": person, "attachments": [], **fields}

    def attachment(id, name):
        return {"id": id, "url": path(name), "fileName": f"{name}.png"}

    messages = [
        message("1", attachments=[attachment("1", "sent"), attachment("2", "again")]),
        # Somebody sent a picture that is also their avatar
        message("2", attachments=[attachment("3", "avatar-of-another-chat")]),
        message("3", stickers=[{"id": "1", "sourceUrl": path("sticker")}]),
        message("4", embeds=[{"thumbnail": {"url": path("preview")}}]),
        message("5", reactions=[{"emoji": emoji, "count": 1, "users": [person]}]),
        # It can't be used, so its photo is lost
        {"id": "6", "attachments": [attachment("4", "lost")]},
    ]
    data = {
        "guild": {"id": "0", "name": "Direct Messages", "iconUrl": path("server")},
        "channel": {"id": "1", "type": "DirectTextChat", "name": "Blake"},
        "messages": messages,
        "messageCount": len(messages),
    }
    (export / "chat.json").write_text(json.dumps(data, indent=2))

    code, events, _, output = run(tmp_path, str(export))
    assert code == 0, output[-3000:]
    assert entries(tmp_path / "out") == {"lost.png": UNACCOUNTED}
    (check,) = checked(events)
    assert (check["status"], check["unaccounted"]) == ("complete", 1)
    assert check["left_out"] == {"emoji": 2, "link_preview": 1, "profile_picture": 2}
