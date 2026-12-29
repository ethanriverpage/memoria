"""Tests for photos and videos that don't belong to a message."""

import json
import shutil

import pytest

from tests.helpers.export_state import snapshot
from tests.helpers.sample_exports import SAMPLES
from tests.helpers.snapchat_zips import make_export
from viewer.processors import snapchat
from viewer.processors.google_photos import GooglePhotosProcessor
from viewer.processors.instagram_media import InstagramMediaProcessor
from viewer.processors.registry import get_registry
from viewer.processors.snapchat_memories import SnapchatMemoriesProcessor
from viewer.processors.types import MISSING_TIMESTAMP


@pytest.mark.parametrize(
    ("processor", "sample"),
    [
        (GooglePhotosProcessor(), "google-alexrivera-20251007"),
        (SnapchatMemoriesProcessor(), "snapchat-alexrivera-20240610"),
        (InstagramMediaProcessor(), "instagram-alexrivera-20210105"),
        (InstagramMediaProcessor(), "instagram-alexrivera-20221116"),
        (InstagramMediaProcessor(), "instagram-alexrivera-20251007"),
    ],
)
def test_samples(processor, sample):
    export = SAMPLES / sample
    before = snapshot(export)
    assert processor.detect(export) == (True, 1.0)
    items = list(processor.extract(export))
    assert len(items) == processor.estimate_count(export) > 0
    assert all(item.file.exists() for item in items)
    assert sum(item.timestamp != MISSING_TIMESTAMP for item in items) >= len(items) - 1
    assert snapshot(export) == before


@pytest.mark.parametrize("sample", ["imessage-mac-20251202", "discord-alexrivera-20251204"])
def test_other_exports(sample):
    for processor in (
        GooglePhotosProcessor(), SnapchatMemoriesProcessor(), InstagramMediaProcessor()
    ):
        assert processor.detect(SAMPLES / sample) == (False, 0.0)


class TestGooglePhotos:
    def test_details(self, tmp_path):
        album = tmp_path / "Takeout/Google Photos/Trip"
        album.mkdir(parents=True)
        (album / "metadata.json").write_text(json.dumps({"title": "Trip: 2024"}))
        (album / "a.jpg").write_bytes(b"a")
        (album / "b.jpg").write_bytes(b"b")
        (album / "a.jpg.supplemental-metadata.json").write_text(
            json.dumps({
                "title": "a.jpg",
                "description": "At the lake",
                "photoTakenTime": {"timestamp": "1700000000"},
            })
        )
        a, b = GooglePhotosProcessor().extract(tmp_path)
        assert (a.caption, a.album) == ("At the lake", "Trip: 2024")
        assert a.timestamp.isoformat() == "2023-11-14T22:13:20+00:00"
        assert (b.caption, b.timestamp) == (None, MISSING_TIMESTAMP)


class TestMemories:
    def test_zips(self, tmp_path, monkeypatch):
        monkeypatch.setattr(snapchat, "get_db_path", lambda: tmp_path / "data/messages.db")
        export = make_export(tmp_path / "snapchat-alexrivera-20231201")
        processor = SnapchatMemoriesProcessor()
        assert processor.detect(export) == (True, 1.0)
        assert processor.estimate_count(export) == 2
        assert not (tmp_path / "data").exists()  # Only unpacked for an import
        paths = [item.file.source_path for item in processor.extract(export)]
        assert len(paths) == 2 and all(p.is_file() for p in paths)
        assert all(tmp_path / "data" in p.parents for p in paths)
        assert [i.file.source_path for i in processor.extract(export)] == paths

    def test_zips_with_messages_only(self, tmp_path):
        export = make_export(tmp_path / "snapchat-alexrivera-20231201", memories=False)
        assert SnapchatMemoriesProcessor().detect(export) == (False, 0.0)

    def test_next_to_messages(self, tmp_path):
        """One export, although both of its folders look like one."""
        export = tmp_path / "snapchat-alexrivera-20240610"
        shutil.copytree(SAMPLES / "snapchat-alexrivera-20251017", export)
        source = SAMPLES / "snapchat-alexrivera-20240610"
        if (source / "memories").is_dir():
            source = source / "memories"
        shutil.copytree(source, export / "memories")
        found = get_registry().scan_import_directory(tmp_path)
        assert [(e.path, e.platform.value) for e in found] == [
            (export, "snapchat"), (export, "snapchat_memories")
        ]

    def test_names_never_lead_out_of_the_export(self, tmp_path):
        (tmp_path / "x/memories/media").mkdir(parents=True)
        (tmp_path / "x/memories/metadata.json").write_text(
            json.dumps([{"date": "bad", "media_filename": "../../../secret.jpg"}])
        )
        (item,) = SnapchatMemoriesProcessor().extract(tmp_path / "x")
        assert item.file.source_path == tmp_path / "x/memories/media/secret.jpg"
        assert item.timestamp == MISSING_TIMESTAMP


class TestInstagram:
    def test_albums(self):
        items = InstagramMediaProcessor().extract(SAMPLES / "instagram-alexrivera-20251007")
        albums = {item.album for item in items}
        assert {"Posts", "Archived posts", "Reels", "Stories", "Profile photos"} == albums

    def test_links_never_lead_out_of_the_export(self, tmp_path):
        sample = "instagram-alexrivera-20251007"
        export = tmp_path / sample
        shutil.copytree(SAMPLES / sample, export)
        (tmp_path / "secret.jpg").write_bytes(b"x")
        page = export / "your_instagram_activity/media/posts_1.html"
        text = page.read_text(encoding="utf-8")
        start = text.index("media/posts/")
        end = text.index('"', start)
        page.write_text(
            text.replace(text[start:end], "media/../../secret.jpg"), encoding="utf-8"
        )
        for item in InstagramMediaProcessor().extract(export):
            assert item.file.source_path.resolve().is_relative_to(export.resolve())
