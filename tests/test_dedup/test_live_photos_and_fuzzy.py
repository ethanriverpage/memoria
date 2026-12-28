#!/usr/bin/env python3
"""Tests that dedup never splits Live Photos or fuzzy-matches unsafe file types."""

import json

import pytest

from common.dedup.catalog import catalog_from_preprocessed
from common.dedup.config import DedupConfig
from common.dedup.database import HashDatabase
from common.dedup.service import DeduplicationService, is_file_primary_by_hash
from processors.google_photos.processor import GooglePhotosProcessor
from processors.imessage.processor import IMessageProcessor

PHASH = "ab" * 32


def entry(path, content_hash, processor="iMessage", keys=None, size=100, phash=None):
    return {
        "source_path": path,
        "content_hash": content_hash,
        "perceptual_hash": phash,
        "file_size": size,
        "dimensions": (100, 100),
        "metadata": {"live_photo_pair_keys": keys} if keys else {},
        "_processor": processor,
    }


@pytest.fixture
def analyze(tmp_path):
    """Return a function giving (manifest, kept paths) for catalog entries."""

    def _analyze(entries, fuzzy=False):
        db = HashDatabase(tmp_path / "dedup.db")
        for e in entries:
            db.write_catalog_entries_batch("run", e["_processor"], [e])
        config = DedupConfig(
            enabled=True, use_perceptual=fuzzy, database_path=tmp_path / "dedup.db"
        )
        manifest = DeduplicationService(db=db, config=config).analyze_from_db("run")
        manifest = json.loads(json.dumps(manifest))  # workers read it from disk
        kept = {
            e["source_path"]
            for e in entries
            if is_file_primary_by_hash(
                manifest, e["content_hash"], e["_processor"], e["source_path"]
            )
        }
        return manifest, kept

    return _analyze


class TestFuzzyMatching:
    def test_off_by_default(self, monkeypatch):
        monkeypatch.delenv("DEDUP_USE_PERCEPTUAL", raising=False)
        assert DedupConfig().use_perceptual is False
        assert DedupConfig.from_env().use_perceptual is False

    def test_can_be_enabled(self, monkeypatch):
        monkeypatch.setenv("DEDUP_USE_PERCEPTUAL", "true")
        assert DedupConfig.from_env().use_perceptual is True

    def test_images_match_when_enabled(self, analyze):
        files = [
            entry("/a.jpg", "h1", phash=PHASH, size=200),
            entry("/b.jpg", "h2", "Discord", phash=PHASH),
        ]
        assert analyze(files, fuzzy=True)[1] == {"/a.jpg"}

    @pytest.mark.parametrize("ext", ["mp4", "MOV", "gif"])
    def test_moving_images_never_match(self, analyze, ext):
        """The hash only covers the first frame; stale cached hashes are ignored."""
        files = [
            entry(f"/a.{ext}", "h1", phash=PHASH),
            entry(f"/b.{ext}", "h2", "Discord", phash=PHASH),
        ]
        assert len(analyze(files, fuzzy=True)[1]) == 2

    def test_identical_videos_still_deduplicate(self, analyze):
        files = [entry("/a.mp4", "h1"), entry("/b.mp4", "h1", "Discord")]
        assert len(analyze(files)[1]) == 1


class TestLivePhotoPairs:
    def test_identical_pairs_keep_one_whole_pair(self, analyze):
        """Database order is interleaved, as with parallel cataloging."""
        files = [
            entry("/i/a.heic", "still", "iMessage", ["k"]),
            entry("/g/a.mov", "video", "Google Photos", ["g"]),
            entry("/g/a.heic", "still", "Google Photos", ["g"]),
            entry("/i/a.mov", "video", "iMessage", ["k"]),
        ]
        manifest, kept = analyze(files)
        assert kept == {"/i/a.heic", "/i/a.mov"}
        assert manifest["statistics"]["duplicates_found"] == 2

    def test_pair_preferred_over_lone_still(self, analyze):
        files = [
            entry("/g/a.heic", "still", "Google Photos"),
            entry("/i/a.heic", "still", "iMessage", ["k"]),
            entry("/i/a.mov", "video", "iMessage", ["k"]),
        ]
        assert analyze(files)[1] == {"/i/a.heic", "/i/a.mov"}

    def test_still_kept_when_only_videos_differ(self, analyze):
        files = [
            entry("/g/a.heic", "still", "Google Photos", ["g"]),
            entry("/g/a.mov", "video1", "Google Photos", ["g"]),
            entry("/i/a.heic", "still", "iMessage", ["k"]),
            entry("/i/a.mov", "video2", "iMessage", ["k"]),
        ]
        manifest, kept = analyze(files)
        assert len(kept) == 4
        assert manifest["statistics"]["duplicates_found"] == 0
        assert manifest["statistics"]["space_saved_bytes"] == 0

    def test_video_kept_when_only_stills_differ(self, analyze):
        files = [
            entry("/g/a.jpg", "still1", "Google Photos", ["g"]),
            entry("/g/a.mov", "video", "Google Photos", ["g"]),
            entry("/i/a.heic", "still2", "iMessage", ["k"]),
            entry("/i/a.mov", "video", "iMessage", ["k"]),
        ]
        assert len(analyze(files)[1]) == 4

    def test_fuzzy_match_does_not_split_pair(self, analyze):
        """A larger re-encode of the still must not orphan the video."""
        files = [
            entry("/i/a.heic", "still", "iMessage", ["k"], phash=PHASH),
            entry("/i/a.mov", "video", "iMessage", ["k"]),
            entry("/g/a.jpg", "big", "Google Photos", size=999, phash=PHASH),
        ]
        assert len(analyze(files, fuzzy=True)[1]) == 3

    def test_same_key_in_other_export_is_not_a_pair(self, analyze):
        files = [
            entry("/g/a.jpg", "x", "Google Photos", ["k"]),
            entry("/i/a.jpg", "x", "iMessage"),
            entry("/i/a.mov", "v", "iMessage", ["k"]),
        ]
        manifest, kept = analyze(files)
        assert len(kept) == 2
        assert manifest["live_photo_keep"] == {}


class TestPairKeysReachCatalog:
    """The pairing must survive from preprocessed metadata into the catalog."""

    @pytest.fixture(autouse=True)
    def _isolated_cache(self, tmp_path, monkeypatch):
        from common.dedup.config import reset_config

        monkeypatch.setenv("DEDUP_DATABASE_PATH", str(tmp_path / "cache.db"))
        reset_config()
        yield
        reset_config()

    @staticmethod
    def _files(tmp_path):
        still, video = tmp_path / "IMG_1.HEIC", tmp_path / "IMG_1.MOV"
        still.write_bytes(b"still")
        video.write_bytes(b"video")
        return still, video

    @staticmethod
    def _keys(entries):
        return [e["metadata"].get("live_photo_pair_keys") for e in entries]

    def test_google_photos(self, tmp_path):
        media = [
            {
                "filename": p.name,
                "source_path": str(p),
                "content_hash": p.suffix,
                "capture_timestamp": "2024-01-01 00:00:00 UTC",
                "albums": [],
            }
            for p in self._files(tmp_path)
        ]
        (tmp_path / "metadata.json").write_text(
            json.dumps({"export_info": {"export_username": "u"}, "media_files": media})
        )
        keys = self._keys(GooglePhotosProcessor.build_catalog(str(tmp_path)))
        assert len(keys) == 2 and keys[0] and keys[0] == keys[1]

    def test_imessage(self, tmp_path):
        paths = self._files(tmp_path)
        messages = [
            {
                "media_files": [p.name],
                "source_paths": {p.name: str(p)},
                "created": "2024-01-01 00:00:00 UTC",
                "live_photo_pair_keys": ["dir"],
            }
            for p in paths
        ]
        (tmp_path / "metadata.json").write_text(
            json.dumps(
                {
                    "export_info": {"export_username": "u"},
                    "conversations": {"c": {"title": "c", "messages": messages}},
                    "file_hashes": {p.name: p.suffix for p in paths},
                }
            )
        )
        keys = self._keys(IMessageProcessor.build_catalog(str(tmp_path)))
        assert keys == [["dir"], ["dir"]]

        default = catalog_from_preprocessed("iMessage", tmp_path)
        assert self._keys(default) == [["dir"], ["dir"]]


class TestGooglePhotosOutputNames:
    """End-to-end naming for files that share a capture second."""

    @staticmethod
    def _process(tmp_path, names):
        import shutil

        from PIL import Image

        if not shutil.which("exiftool"):
            pytest.skip("exiftool not installed")

        work, out = tmp_path / "work", tmp_path / "out"
        media = []
        for i, name in enumerate(names):
            path = tmp_path / str(i) / name
            path.parent.mkdir(parents=True)
            Image.new("RGB", (20, 20), (i * 50, 0, 0)).save(
                path, "PNG" if path.suffix == ".png" else "JPEG"
            )
            media.append(
                {
                    "filename": f"{i}{path.suffix}",
                    "source_path": str(path),
                    "content_hash": f"hash{i}",
                    "capture_timestamp": "2024-01-01T00:00:00Z",
                    "albums": ["a"],
                }
            )
        work.mkdir()
        (work / "metadata.json").write_text(
            json.dumps(
                {
                    "export_info": {
                        "export_path": str(tmp_path),
                        "export_name": "google-u-20240101",
                        "export_username": "u",
                        "processed_date": "2024-01-01T00:00:00Z",
                    },
                    "media_files": media,
                    "file_hashes": {},
                }
            )
        )
        assert GooglePhotosProcessor.process(str(work), str(out), threads=1)
        return [p for p in out.rglob("*") if p.suffix in (".jpg", ".png")]

    @pytest.mark.parametrize(
        "names",
        [
            ["IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg"],  # burst
            ["IMG_1.jpg", "IMG_1.jpg", "IMG_1.jpg"],  # same name, different albums
        ],
    )
    def test_same_second_photos_do_not_overwrite(self, tmp_path, names):
        assert len(self._process(tmp_path, names)) == 3

    def test_paired_files_share_a_base_name(self, tmp_path):
        # A PNG stands in for the second half; only the extension matters here
        files = self._process(tmp_path, ["IMG_1.jpg", "IMG_1.png"])
        assert len(files) == 2 and len({p.stem for p in files}) == 1
