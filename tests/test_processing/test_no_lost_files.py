"""Regression tests: every media file in an export must reach the output once."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from common.dedup.database import HashDatabase
from common.failures import FailureTracker
from common.files.naming import FilenameGenerator
from common.files.scanner import iter_media_files
from common.output.progress import PHASE_PROCESS, progress_bar
from processors.base import ProcessorBase
from processors.google_chat.processor import GoogleChatProcessor
from processors.google_photos.processor import pair_live_photos
from processors.google_voice.processor import GoogleVoiceProcessor
from processors.instagram_messages.preprocess import InstagramMessagesPreprocessor
from processors.instagram_messages.processor import InstagramMessagesProcessor
from processors.instagram_public_media.processor import InstagramPublicMediaProcessor
from processors.preprocess_base import CopyTask
from tests.fixtures.generators import (
    create_google_chat_export,
    create_google_photos_export,
    create_google_voice_export,
    create_instagram_messages_export,
    create_instagram_public_export,
)
from tests.fixtures.media_samples import write_media_file

REPO_ROOT = Path(__file__).resolve().parents[2]
CHAT_DATE = "Friday, January 1, 2021 at 12:00:00 PM UTC"

needs_exiftool = pytest.mark.skipif(
    shutil.which("exiftool") is None, reason="exiftool not installed"
)


def write_unique_jpg(path: Path, marker: str) -> Path:
    """Write a JPEG whose content differs from every other marker's."""
    write_media_file(path)
    path.write_bytes(path.read_bytes() + marker.encode())
    return path


def chat_export(root: Path, attachments: list[str]) -> Path:
    return create_google_chat_export(
        root,
        conversations={
            "Groups/Space AAAAtest123": [
                {
                    "creator": {"name": "Sam", "email": "sam@example.com"},
                    "created_date": CHAT_DATE,
                    "text": "Hello!",
                    "attached_files": [{"export_name": name} for name in attachments],
                }
            ]
        },
    )


def preprocess(processor, export: Path, cache: Path) -> dict:
    cache.mkdir(parents=True, exist_ok=True)
    assert processor.preprocess(str(export), str(cache))
    return json.loads((cache / "metadata.json").read_text())


class TestFilenames:
    def test_generate_base_skips_names_taken_by_any_extension(self):
        gen = FilenameGenerator("google", "me", service="photos")
        video = gen.generate("2021-01-01 12:00:00 UTC", ".mov")
        base = gen.generate_base("2021-01-01 12:00:00 UTC", [".heic", ".mov"])
        assert f"{base}.mov" != video
        # Both names are now reserved
        assert gen.generate("2021-01-01 12:00:00 UTC", ".mov") != f"{base}.mov"
        assert gen.generate("2021-01-01 12:00:00 UTC", ".heic") != f"{base}.heic"

    def test_numbered_name_does_not_replace_a_real_one(self, tmp_path):
        pre = InstagramMessagesPreprocessor(tmp_path, tmp_path / "out")
        names = [
            pre._get_unique_filename(name)
            for name in ("a.jpg", "a_1.jpg", "a.jpg", "a_1.jpg", "a.jpg")
        ]
        assert len(set(names)) == len(names)


class TestHashWithDedup:
    def test_first_task_is_primary_and_repeats_are_kept(self, tmp_path):
        pre = InstagramMessagesPreprocessor(tmp_path, tmp_path / "out")
        big = write_unique_jpg(tmp_path / "first.jpg", "same")
        copies = [
            write_unique_jpg(tmp_path / f"copy{i}.jpg", "same") for i in range(20)
        ]
        results = pre.hash_with_dedup(
            [CopyTask(p, p.name, {"n": i}) for i, p in enumerate([big, *copies, big])]
        )
        assert results[big].is_duplicate is False
        assert all(results[p].is_duplicate for p in copies)

    def test_new_database_can_be_opened_by_many_threads(self, tmp_path):
        for i in range(10):
            path = tmp_path / f"{i}.db"
            with ThreadPoolExecutor(16) as pool:
                list(pool.map(lambda _, p=path: HashDatabase(p), range(16)))


class TestProgress:
    def test_abandoned_bar_does_not_break_the_next(self):
        abandoned = progress_bar([1, 2], PHASE_PROCESS, "first")
        next(abandoned)
        assert list(progress_bar([1, 2], PHASE_PROCESS, "second")) == [1, 2]


class TestScanner:
    def test_underscore_files_are_media(self, tmp_path):
        for name in ("_MG_1234.JPG", "._MG_1234.JPG", ".hidden.jpg"):
            write_media_file(tmp_path / name)
        assert [p.name for p in iter_media_files(tmp_path)] == ["_MG_1234.JPG"]


class TestLivePhotoPairs:
    @staticmethod
    def entry(filename: str, title: str, ts: str = "2021-01-01 12:00:00 UTC") -> dict:
        return {"filename": filename, "title": title, "capture_timestamp": ts}

    def test_pairs_shortened_names_by_title(self):
        still = self.entry("a-very-long-na.HEIC", "a-very-long-name.HEIC")
        video = self.entry("a-very-long-n.MOV", "a-very-long-name.HEIC")
        partners = pair_live_photos([video, still])
        assert partners == {id(video): still, id(still): video}

    def test_edited_copy_does_not_take_the_video(self):
        edited = self.entry("IMG_1-edited.HEIC", "IMG_1.HEIC")
        still = self.entry("IMG_1.HEIC", "IMG_1.HEIC")
        video = self.entry("IMG_1.MOV", "IMG_1.HEIC")
        partners = pair_live_photos([edited, still, video])
        assert partners[id(video)] is still
        assert id(edited) not in partners

    def test_photos_are_never_paired_with_photos(self):
        a = self.entry("IMG_1.HEIC", "IMG_1.HEIC")
        b = self.entry("IMG_1.JPG", "IMG_1.HEIC")
        assert pair_live_photos([a, b]) == {}


class TestGoogle:
    def test_chat_attachments_with_the_same_name(self, tmp_path):
        export = chat_export(
            tmp_path / "google-testuser-20250101", ["image.jpg", "image.jpg"]
        )
        folder = export / "Google Chat/Groups/Space AAAAtest123"
        write_unique_jpg(folder / "image.jpg", "one")
        write_unique_jpg(folder / "image(1).jpg", "two")
        metadata = preprocess(GoogleChatProcessor, export, tmp_path / "cache")
        message = metadata["conversations"][0]["messages"][0]
        assert {Path(p).name for p in message["source_paths"].values()} == {
            "image.jpg",
            "image(1).jpg",
        }

    def test_chat_inside_takeout_folder(self, tmp_path):
        export = tmp_path / "google-testuser-20250101"
        chat_export(export / "Takeout", ["image.jpg"])
        assert GoogleChatProcessor.detect(export)
        assert GoogleChatProcessor.needs_preprocessing(str(export))
        metadata = preprocess(GoogleChatProcessor, export, tmp_path / "cache")
        assert metadata["conversations"][0]["messages"][0]["media_files"]

    @pytest.mark.parametrize(
        "name",
        [
            "+15555550123 - Text - 2021-01-01T12_00_00Z.html",
            "Sam Whitfield - Text - 2021-01-01T12_00_00Z.html",
            "Group Conversation - 2021-01-01T12_00_00Z.html",
        ],
    )
    def test_voice_detects_saved_contacts(self, tmp_path, name):
        calls = tmp_path / "Voice/Calls"
        calls.mkdir(parents=True)
        (calls / name).write_text("<html></html>")
        assert GoogleVoiceProcessor.detect(tmp_path)

    def test_voice_time_is_converted_to_utc(self, tmp_path):
        from processors.google_voice.preprocess import GoogleVoicePreprocessor

        create_google_voice_export(tmp_path / "in")
        pre = GoogleVoicePreprocessor(tmp_path / "in", tmp_path / "out")
        assert pre.parse_timestamp("2016-05-18T11:00:23.648-04:00") == (
            "2016-05-18T15:00:23Z"
        )

    def test_photo_with_unreadable_metadata_is_recorded(self, tmp_path):
        from processors.google_photos.processor import GooglePhotosProcessor

        export = create_google_photos_export(tmp_path / "google-testuser-20250101")
        sidecar = next(
            p
            for p in (export / "Google Photos").rglob("*.json")
            if p.name != "metadata.json"
        )
        sidecar.write_text("{broken")
        cache = tmp_path / "cache"
        cache.mkdir()
        GooglePhotosProcessor.preprocess(str(export), str(cache))
        saved = (cache / "issues/failed-matching/media").rglob("*")
        assert sidecar.stem in {p.name for p in saved}


class TestInstagram:
    def test_public_media_reads_every_page_and_each_video_once(self, tmp_path):
        export = create_instagram_public_export(tmp_path / "instagram-me-20250101")
        html_dir = export / "your_instagram_activity/media"
        write_media_file(export / "media/posts/202102/v.mp4", "mp4")
        # Same filename as a post on the first page, in another folder
        write_unique_jpg(export / "media/posts/202102/photo1.jpg", "other")
        (html_dir / "posts_2.html").write_text(
            '<html><body><div class="pam _3-95 _2ph- _a6-g uiBoxWhite noborder">'
            '<div class="_3-95 _a6-p">'
            '<video src="media/posts/202102/v.mp4">'
            '<a href="media/posts/202102/v.mp4">Video</a></video>'
            '<a href="media/posts/202102/photo1.jpg"></a></div>'
            '<div class="_3-94 _a6-o">Feb 03, 2021 1:00 pm</div></div></body></html>'
        )
        metadata = preprocess(InstagramPublicMediaProcessor, export, tmp_path / "cache")
        sources = [
            Path(p).relative_to(export).as_posix()
            for post in metadata["media"]
            for p in post["source_paths"].values()
        ]
        assert sorted(sources) == [
            "media/archived_posts/202101/photo2.jpg",
            "media/posts/202101/photo1.jpg",
            "media/posts/202102/photo1.jpg",
            "media/posts/202102/v.mp4",
        ]

    def test_messages_reads_every_page(self, tmp_path):
        export = create_instagram_messages_export(tmp_path / "instagram-me-20250101")
        inbox = export / "your_instagram_activity/messages/inbox/otheruser_123456"
        for page in ("message_2.html", "message_10.html"):
            shutil.copy(inbox / "message_1.html", inbox / page)
        pre = InstagramMessagesPreprocessor(export, tmp_path / "out")
        assert [p.name for _, p in pre.scan_conversations()] == [
            "message_1.html",
            "message_2.html",
            "message_10.html",
        ]

    @pytest.mark.parametrize(
        "name, messages_dir",
        [
            ("instagram-alexrivera-20251007", "your_instagram_activity/messages"),
            ("instagram-alexrivera-20221116", "messages"),
        ],
    )
    def test_message_requests_are_included(self, tmp_path, name, messages_dir):
        messages = tmp_path / name / messages_dir
        shutil.copytree(REPO_ROOT / "fixtures/exports" / name / messages_dir, messages)

        def sources(cache):
            metadata = preprocess(InstagramMessagesProcessor, tmp_path / name, cache)
            return {
                Path(p).relative_to(messages).as_posix().split("/", 1)[1]
                for conversation in metadata["conversations"]
                for message in conversation["messages"]
                for p in message.get("source_paths", {}).values()
            }

        before = sources(tmp_path / "before")
        # Move a conversation with media from the inbox to the requests
        conversation = messages / "inbox" / sorted(before)[0].split("/")[0]
        moved = messages / "message_requests" / conversation.name
        moved.parent.mkdir(exist_ok=True)
        conversation.rename(moved)
        for page in moved.glob("message_*.html"):
            html = page.read_text(encoding="utf-8")
            page.write_text(
                html.replace("messages/inbox/", "messages/message_requests/"),
                encoding="utf-8",
            )

        assert sources(tmp_path / "after") == before

    def test_voice_messages_are_reported(self, tmp_path):
        export = create_instagram_messages_export(tmp_path / "instagram-me-20250101")
        conversation = export / "your_instagram_activity/messages/inbox/otheruser_123456"
        write_media_file(conversation / "audio/1.mp4", "mp4")
        (conversation / "audio/2.aac").write_bytes(b"voice")

        pre = InstagramMessagesPreprocessor(export, tmp_path / "out")
        catalog = pre.build_file_catalog()

        assert not {"1.mp4", "2.aac"} & set(catalog)
        assert pre.stats["voice_messages_skipped"] == 2
        reported = {Path(e["file_path"]).name for e in pre.failure_tracker.orphaned_media}
        assert reported == {"1.mp4", "2.aac"}


class TestFinishing:
    def test_all_duplicates_is_success(self, tmp_path):
        tracker = FailureTracker("Google Chat", str(tmp_path))
        assert ProcessorBase.finish_without_media(
            "Google Chat", tmp_path, tracker, {}, ["a.jpg"]
        )
        assert not (tmp_path / "issues").exists()

    def test_ambiguous_cases_at_the_same_second_are_kept_apart(self, tmp_path):
        cases = [{"timestamp": "2021-01-01 12:00:00 UTC", "n": n} for n in range(3)]
        ProcessorBase.materialize_ambiguous_cases({"ambiguous_cases": cases}, tmp_path)
        assert len(list((tmp_path / "issues").rglob("match_info.json"))) == 3

    def test_unreadable_date_is_recorded(self, tmp_path):
        tracker = FailureTracker("Google Chat", str(tmp_path))
        photo = write_media_file(tmp_path / "a.jpg")
        assert ProcessorBase.track_missing_timestamp(tracker, photo, "not a date")
        assert ProcessorBase.track_missing_timestamp(tracker, photo, None)
        assert not ProcessorBase.track_missing_timestamp(
            tracker, photo, "2021-01-01 12:00:00 UTC"
        )
        assert tracker.has_failures()

    def test_preprocessing_issues_reach_the_output(self, tmp_path):
        out = tmp_path / "out"
        for name in ("one", "two"):
            work = tmp_path / name
            write_unique_jpg(work / "issues/failed-matching/media/x.jpg", name)
            tracker = FailureTracker("Google Chat", str(tmp_path / f"export-{name}"))
            tracker.add_orphaned_media(work / "x.jpg", "No matching metadata found", {})
            tracker.orphaned_media[0]["context"]["copied_to"] = (
                "issues/failed-matching/media/x.jpg"
            )
            tracker.save_report(work)
            (work / "metadata.json").write_text("{}")
            # Running again must not add more copies
            for _ in range(2):
                ProcessorBase.carry_over_preprocessing_issues(work, out)
        files = {p.name for p in (out / "issues").rglob("*") if p.is_file()}
        assert files == {
            "x.jpg",
            "x_1.jpg",
            "failure-report__preprocessing_one.json",
            "failure-report__preprocessing_two.json",
        }
        # The report has the new name of the file
        report = json.loads(
            (out / "issues/failure-report__preprocessing_two.json").read_text()
        )
        (entry,) = report["failed_matching"]["orphaned_media"]
        assert entry["context"]["copied_to"] == "issues/failed-matching/media/x_1.jpg"

        # Nothing is left of it once the problem is solved
        (tmp_path / "two/issues/failure-report.json").unlink()
        ProcessorBase.carry_over_preprocessing_issues(tmp_path / "two", out)
        assert not (out / "issues/failure-report__preprocessing_two.json").exists()


@needs_exiftool
@pytest.mark.integration
class TestDefaultMode:
    """Whole runs without cross-processor dedup, starting from raw exports."""

    @staticmethod
    def run(tmp_path: Path, *args: str) -> list[str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("IMMICH", "CROSS_PROCESSOR", "DISABLE_PREPROCESSING"))
        }
        env["PREPROCESSING_DIR"] = str(tmp_path / "pre")
        env["CROSS_PROCESSOR_DEDUP"] = "false"
        result = subprocess.run(
            [sys.executable, "memoria.py", *args, "-o", str(tmp_path / "out")]
            + ["--skip-upload"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
        return sorted(p.name for p in (tmp_path / "out").rglob("*.jpg"))

    def test_raw_export_is_processed(self, tmp_path):
        export = chat_export(tmp_path / "in/google-testuser-20250101", ["image.jpg"])
        assert len(self.run(tmp_path, str(export))) == 1

    def test_live_photo_videos_keep_their_photo(self, tmp_path):
        """Live Photo halves are paired by name, whatever that name is."""
        export = tmp_path / "in/imessage-iph13p-20251101"
        shutil.copytree(REPO_ROOT / "fixtures/exports" / export.name, export)
        videos = list(export.rglob("lp_image.MOV"))
        # The sample sends some Live Photos more than once
        different_videos = {video.read_bytes() for video in videos}
        assert different_videos
        for video in videos:
            for half in list(video.parent.glob("lp_image.*")):
                half.rename(half.with_name("IMG_9000" + half.suffix))
        db = sqlite3.connect(export / "SMS/sms.db")
        with db:
            for column in ("filename", "transfer_name"):
                db.execute(
                    f"UPDATE attachment SET {column} ="
                    f" replace({column}, 'lp_image.', 'IMG_9000.')"
                )
        db.close()

        self.run(tmp_path, str(export))

        results = [
            p
            for p in (tmp_path / "out").rglob("*")
            if p.is_file() and "issues" not in p.parts
        ]
        photos = {p.stem for p in results if p.suffix.lower() in (".heic", ".jpg")}
        paired = [
            p for p in results if p.suffix.lower() == ".mov" and p.stem in photos
        ]
        assert len(paired) == len(different_videos)
        assert not list((tmp_path / "out").rglob("IMG_9000*.MOV"))

    @pytest.mark.parametrize("mode", [[], ["--parallel"]])
    def test_exports_of_one_account_do_not_replace_each_other(self, tmp_path, mode):
        for i, date in enumerate(("20250101", "20250201")):
            export = tmp_path / f"in/google-testuser-{date}"
            chat_export(export, ["image.jpg"])
            write_unique_jpg(
                export / "Google Chat/Groups/Space AAAAtest123/image.jpg", str(i)
            )
        # Same top-level folder name, different content: must still be detected
        create_google_photos_export(tmp_path / "in/google-otheruser-20250101")
        names = self.run(tmp_path, "--originals", str(tmp_path / "in"), *mode)
        assert len([n for n in names if "testuser" in n]) == 2
        assert [n for n in names if "otheruser" in n]
