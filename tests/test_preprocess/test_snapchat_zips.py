"""Tests for reading Snapchat's zips the way they are downloaded."""

import json
import shutil
import warnings
import zipfile

import pytest

from common.preprocess import snapchat_zips
from common.preprocess.snapchat_zips import SnapchatZipError
from processors.snapchat_memories.processor import SnapchatMemoriesProcessor
from processors.snapchat_messages.processor import SnapchatMessagesProcessor
from tests.helpers.snapchat_zips import PHOTO, TIME, VIDEO, add, listed, make_export

NAME = "snapchat-alexrivera-20231201"


@pytest.fixture
def export(tmp_path):
    return make_export(tmp_path / NAME)


def add_chat_media(export, *files):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # Repeated names are the point
        with zipfile.ZipFile(export / "mydata~1-3.zip", "w") as archive:
            for name, content, time in files:
                add(archive, f"chat_media/{name}", content, time)


def unpacked_memories(export, target):
    snapchat_zips.unpack_memories(export, target)
    memories = json.loads((target / "memories/metadata.json").read_text())
    return {memory["media_filename"]: memory for memory in memories}


class TestDetection:
    @pytest.mark.parametrize("messages, memories", [(1, 1), (1, 0), (0, 1)])
    def test_what_the_zips_have(self, tmp_path, messages, memories):
        export = make_export(tmp_path / NAME, messages=messages, memories=memories)
        assert SnapchatMessagesProcessor.detect(export) is bool(messages)
        assert SnapchatMemoriesProcessor.detect(export) is bool(memories)
        assert SnapchatMessagesProcessor.needs_preprocessing(str(export)) is bool(messages)
        assert SnapchatMemoriesProcessor.needs_preprocessing(str(export)) is bool(memories)

    def test_other_and_damaged_zips(self, tmp_path):
        (tmp_path / "broken.zip").write_bytes(b"not a zip")
        with zipfile.ZipFile(tmp_path / "other.zip", "w") as archive:
            add(archive, "Takeout/photo.jpg", b"")
        assert not snapchat_zips.has_messages(tmp_path)
        assert not snapchat_zips.has_memories(tmp_path)
        assert snapchat_zips.unpacked_size(tmp_path) == 0


class TestMemories:
    def test_structure(self, export, tmp_path):
        memories = unpacked_memories(export, tmp_path / "out")
        photo, video = memories[f"{PHOTO}-main.jpg"], memories[f"{VIDEO}-main.mp4"]
        assert photo == {
            "date": "2023-11-14 22:13:20 UTC",
            "media_type": "Image",
            "media_filename": f"{PHOTO}-main.jpg",
            "overlay_filename": f"{PHOTO}-overlay.png",
            "latitude": 1.5,
            "longitude": -2.5,
        }
        assert video["date"] == "2023-11-14 22:14:20 UTC"
        assert "latitude" not in video and "overlay_filename" not in video
        folder = tmp_path / "out/memories"
        assert (folder / "overlays" / f"{PHOTO}-overlay.png").is_file()
        assert (folder / "media" / f"{PHOTO}-main.jpg").stat().st_mtime == TIME

    @pytest.mark.parametrize(
        "second, has_location", [("1.5, -2.5", True), ("9.0, 9.0", False)]
    )
    def test_same_second(self, tmp_path, second, has_location):
        items = [listed(TIME), listed(TIME, location=second)]
        export = make_export(tmp_path / NAME, items)
        photo = unpacked_memories(export, tmp_path / "out")[f"{PHOTO}-main.jpg"]
        assert ("latitude" in photo) is has_location

    def test_missing_files_are_reported(self, tmp_path, caplog):
        items = [listed(TIME), listed(TIME + 60, "Video"), listed(TIME + 999)]
        unpacked_memories(make_export(tmp_path / NAME, items), tmp_path / "out")
        assert "lists 1 Memories that are not in the zips" in caplog.text

    def test_unreadable_list_only_costs_locations(self, tmp_path):
        export = make_export(tmp_path / NAME, memories_list="?")
        assert len(unpacked_memories(export, tmp_path / "out")) == 2


class TestMessages:
    def test_repeated_names(self, export, tmp_path):
        name = "2023-11-14_media~.mp4"
        add_chat_media(
            export, (name, b"a", TIME + 9), (name, b"a", TIME + 3), (name, b"b", TIME + 5)
        )
        snapchat_zips.unpack_messages(export, tmp_path / "out")
        folder = tmp_path / "out/messages/chat_media"
        files = {p.name: (p.read_bytes(), p.stat().st_mtime) for p in folder.iterdir()}
        files.pop("2023-11-14_b~abc123.jpg")
        assert files == {
            name: (b"a", TIME + 3),
            "2023-11-14_media~-2.mp4": (b"b", TIME + 5),
        }

    def test_new_name_is_not_taken(self, export, tmp_path):
        first, second = "2023-11-14_media~.mp4", "2023-11-14_media~-2.mp4"
        add_chat_media(
            export, (second, b"c", TIME), (first, b"a", TIME), (first, b"b", TIME)
        )
        snapchat_zips.unpack_messages(export, tmp_path / "out")
        folder = tmp_path / "out/messages/chat_media"
        assert (folder / second).read_bytes() == b"c"
        assert {p.read_bytes() for p in folder.glob("*media~*")} == {b"a", b"b", b"c"}

    def test_a_zip_that_was_downloaded_twice(self, export, tmp_path):
        shutil.copy(export / "mydata~1.zip", export / "mydata~1 (1).zip")
        snapchat_zips.unpack_messages(export, tmp_path / "out")
        assert len(list((tmp_path / "out/messages/chat_media").iterdir())) == 1


class TestProblems:
    @pytest.mark.parametrize("unpack", ["unpack_messages", "unpack_memories"])
    def test_incomplete_download(self, export, tmp_path, unpack):
        path = export / "mydata~1-2.zip"
        path.write_bytes(path.read_bytes()[:-40])
        with pytest.raises(SnapchatZipError, match="mydata~1-2.zip is damaged"):
            getattr(snapchat_zips, unpack)(export, tmp_path / "out")

    def test_damaged_file(self, export, tmp_path):
        add_chat_media(export, ("2023-11-14_b~x.jpg", b"CONTENT", TIME))
        path = export / "mydata~1-3.zip"
        path.write_bytes(path.read_bytes().replace(b"CONTENT", b"CONTEXT"))
        with pytest.raises(SnapchatZipError, match="mydata~1-3.zip is damaged"):
            snapchat_zips.unpack_messages(export, tmp_path / "out")

    def test_different_exports(self, export, tmp_path):
        with zipfile.ZipFile(export / "mydata~2.zip", "w") as archive:
            add(archive, "json/chat_history.json", '{"other": []}')
        with pytest.raises(SnapchatZipError, match="different exports"):
            snapchat_zips.unpack_messages(export, tmp_path / "out")

    def test_not_enough_space(self, export, tmp_path, monkeypatch):
        usage = shutil.disk_usage(tmp_path)._replace(free=1000)
        monkeypatch.setattr(snapchat_zips.shutil, "disk_usage", lambda _: usage)
        with pytest.raises(SnapchatZipError, match="free space"):
            snapchat_zips.unpack_memories(export, tmp_path / "out")
        assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "processor, files",
    [
        (SnapchatMessagesProcessor, {"2023-11-14_b~abc123.jpg"}),
        (SnapchatMemoriesProcessor, {f"{PHOTO}-main.jpg", f"{VIDEO}-main.mp4"}),
    ],
)
def test_preprocessing(export, tmp_path, processor, files):
    before = {p.name: p.read_bytes() for p in export.iterdir()}
    for _ in range(2):  # Also after an attempt that was stopped
        result = processor.preprocess(str(export), str(tmp_path / "cache"))
    assert result == str(tmp_path / "cache")
    text = (tmp_path / "cache/metadata.json").read_text()
    assert json.loads(text)["export_info"]["export_username"] == "alexrivera"
    assert all(name in text for name in files)
    assert {p.name: p.read_bytes() for p in export.iterdir()} == before


def test_unpacked_files_are_preferred(export):
    """Zips that were left next to their unpacked files are not used a second time."""
    (export / "json").mkdir()
    for name in snapchat_zips.HISTORIES:
        (export / "json" / name).write_text("{}")
    (export / "chat_media").mkdir()
    cache = export.parent / "cache"
    SnapchatMessagesProcessor.preprocess(str(export), str(cache))
    assert not (cache / "unpacked").exists()
