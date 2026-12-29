"""The parts that runs are made of."""

import json
import os
import re
from pathlib import Path

import pytest

from tests.helpers.sample_exports import copy_sample_exports
from viewer.runs import processes
from viewer.runs.exports import ExportError, ExportFolder
from viewer.runs.problems import (
    OTHER,
    count_set_aside,
    describe_reason,
    list_problem_files,
    summarize_problems,
)
from viewer.runs.progress import RunProgress, read_events

ROOT = Path(__file__).resolve().parents[3]
RUN = "run_0123456789ab"


class TestProc:
    """Linux lists processes as files."""

    def make(self, root, pid, state, group, environment):
        (root / str(pid)).mkdir()
        stat = f"{pid} (odd ) name) {state} 1 {group} {group} 0"
        (root / str(pid) / "stat").write_text(stat)
        (root / str(pid) / "environ").write_bytes(environment)

    def test_reads_group_state_and_environment(self, tmp_path):
        marker = f"MEMORIA_RUN_ID={RUN}".encode()
        self.make(tmp_path, 10, "S", 10, b"A=1\0" + marker + b"\0")
        self.make(tmp_path, 11, "R", 10, marker + b"\0B=\xff\0")
        self.make(tmp_path, 12, "Z", 10, marker)
        self.make(tmp_path, 13, "S", 13, b"A=" + marker + b"\0")
        (tmp_path / "14").mkdir()  # Ended while it was read
        (tmp_path / "meminfo").touch()
        found = {p: env for p, env in processes._from_proc(tmp_path)}
        assert sorted((p.pid, p.group) for p in found) == [(10, 10), (11, 10), (13, 13)]
        assert [
            p.pid for p, env in sorted(found.items()) if marker.decode() in env
        ] == [10, 11]

    def test_unknown_is_not_the_same_as_none(self, tmp_path):
        with pytest.raises(processes.ProcessListError):
            list(processes._from_proc(tmp_path / "missing"))


class TestEvents:
    def line(self, **fields):
        return json.dumps({"run_id": RUN, **fields}) + "\n"

    def test_unfinished_line_is_left_for_later(self, tmp_path):
        path = tmp_path / "events"
        path.write_text(self.line(type="run_started") + '{"run_id"')
        page = read_events(path, RUN)
        assert [e["type"] for e in page.events] == ["run_started"]
        with path.open("a") as f:
            f.write(f': "{RUN}", "type": "warning"}}\n')
        assert [e["type"] for e in read_events(path, RUN, page.next).events] == [
            "warning"
        ]

    def test_bad_lines_and_positions(self, tmp_path):
        path = tmp_path / "events"
        path.write_text(
            "nonsense\n[1]\n" + self.line(type="a") + self.line(type="b"),
        )
        assert [e["type"] for e in read_events(path, RUN).events] == ["a", "b"]
        # In the middle of "a"
        assert [e["type"] for e in read_events(path, RUN, 20).events] == ["b"]
        assert read_events(path, RUN, 10**6) == ([], 10**6, False)
        assert read_events(tmp_path / "missing", RUN) == ([], 0, False)


def progress(*events):
    result = RunProgress()
    for type_, fields in events:
        result.add({"type": type_, **fields})
    result.close()
    return result


PROCESSED = [
    ("processor_started", {"export": "a", "processor": "P"}),
    ("processor_finished", {"export": "a", "processor": "P", "status": "succeeded"}),
]
UPLOADED = [
    ("upload_started", {"album": "A"}),
    ("upload_finished", {"album": "A", "status": "succeeded"}),
]
END = ("run_finished", {"status": "succeeded", "uploads_failed": 0})


def warning(code, **fields):
    return ("warning", {"code": code, "message": "", **fields})


class TestUploadResult:
    @pytest.mark.parametrize(
        ("events", "result"),
        [
            ([*PROCESSED, *UPLOADED, END], ("complete", None)),
            (
                [*PROCESSED, *UPLOADED, warning("tagging_failed"), END],
                ("complete", None),
            ),
            (
                [*PROCESSED, *UPLOADED, warning("no_upload_targets"), END],
                ("complete", None),
            ),
            (
                [
                    *PROCESSED,
                    *UPLOADED,
                    ("run_finished", {"status": "succeeded", "uploads_failed": 1}),
                ],
                ("incomplete", "upload_failed"),
            ),
            (
                [*PROCESSED, *UPLOADED, ("upload_started", {"album": "B"}), END],
                ("incomplete", "upload_failed"),
            ),
            ([*PROCESSED, *UPLOADED], ("incomplete", "run_not_finished")),
            (
                [*PROCESSED, *UPLOADED, ("run_finished", {"status": "interrupted"})],
                ("incomplete", "run_not_finished"),
            ),
            (
                [
                    *UPLOADED,
                    PROCESSED[0],
                    ("processor_finished", {**PROCESSED[1][1], "status": "failed"}),
                    ("run_finished", {"status": "failed", "uploads_failed": 0}),
                ],
                ("incomplete", "processing_failed"),
            ),
            *(
                ([*PROCESSED, *UPLOADED, warning(code), END], ("incomplete", code))
                for code in ("uploads_unfinished", "upload_not_attempted")
            ),
            *(
                ([*PROCESSED, warning(code), END], ("not_attempted", code))
                for code in (
                    "immich_not_configured",
                    "immich_auth_failed",
                    "immich_cli_missing",
                    "upload_not_attempted",
                    "no_upload_targets",
                )
            ),
            ([*PROCESSED, END], ("not_attempted", "upload_not_attempted")),
            ([], ("not_attempted", "run_not_finished")),
        ],
    )
    def test_result(self, events, result):
        assert progress(*events).upload_result() == result

    def test_exports_that_could_only_be_processed_one_by_one(self):
        together = {"export": None, "exports": ["a", "b"], "processor": "P"}
        result = progress(
            ("processor_started", together),
            ("processor_finished", {**together, "status": "failed"}),
            warning("consolidation_failed", processor="P", exports=["a", "b"]),
            *PROCESSED,
            *UPLOADED,
            ("run_finished", {"status": "failed", "uploads_failed": 0}),
        )
        assert result.upload_result() == ("complete", None)


class TestExportFolder:
    @pytest.fixture
    def root(self, tmp_path):
        root = tmp_path / "exports"
        (root / "good/sub").mkdir(parents=True)
        (root / ".hidden").mkdir()
        (root / "file").touch()
        (tmp_path / "secret").mkdir()
        (tmp_path / "exports-other").mkdir()
        (root / "out").symlink_to(tmp_path / "secret")
        (root / "near").symlink_to(tmp_path / "exports-other")
        (root / "self").symlink_to(root)
        (root / "loop").symlink_to(root / "loop")
        (root / "alias").symlink_to(root / "good")
        return root

    def test_names(self, root):
        assert ExportFolder(root).names() == ["alias", "good"]
        assert ExportFolder(root / "missing").names() == []

    @pytest.mark.parametrize(
        "name",
        ["", ".", "..", "../secret", "good/sub", "good/", "/etc", "./good"]
        + ["GOOD", "good\0", "out", "near", "self", "loop", ".hidden", "file", "-o"],
    )
    def test_only_exact_names(self, root, name):
        with pytest.raises(ExportError) as error:
            ExportFolder(root).resolve(name)
        assert error.value.code == "EXPORT_NOT_FOUND"

    def test_links_in_an_export(self, root, tmp_path):
        folder = ExportFolder(root)
        (root / "good/sub/inside").symlink_to(root / "good")
        assert folder.resolve("good") == root.resolve() / "good"
        (root / "good/sub/outside").symlink_to(tmp_path / "secret")
        with pytest.raises(ExportError) as error:
            folder.resolve("good")
        assert error.value.code == "EXPORT_LINKS_OUTSIDE"
        assert str(tmp_path) not in str(error.value)

    def test_root_can_be_a_link(self, root, tmp_path):
        (tmp_path / "link").symlink_to(root)
        assert ExportFolder(tmp_path / "link").resolve("good").is_dir()


class TestProblems:
    def test_only_fixed_texts_and_counts(self, tmp_path):
        issues = tmp_path / "Discord/me/messages/issues"
        issues.mkdir(parents=True)
        report = {
            "processor_name": "Discord",
            "export_directory": "/private/place",
            "failed_matching": {
                "orphaned_media": [
                    {"reason": "No matching metadata found", "media": "IMG_1.jpg"},
                    {"reason": "No matching metadata found"},
                ],
                "orphaned_metadata": [
                    {"reason": "Media ID 'b~SECRET' referenced but file not found"},
                    {"reason": "Download failed: /private/SECRET.jpg"},
                ],
            },
            "failed_processing": [{"reason": "SECRET.jpg broke"}],
            "export_failures": [],
        }
        (issues / "failure-report.json").write_text(json.dumps(report))
        (issues / "failure-report__x.json").write_text(json.dumps(report))
        (issues / "failure-report__half.json").write_text('{"processor_name"')
        problems = summarize_problems(tmp_path)
        assert problems[0] == {
            "kind": "unmatched_media",
            "reason": "No details were found for this file",
            "count": 4,
            "processors": ["Discord"],
        }
        assert sum(p["count"] for p in problems) == 10
        text = json.dumps(problems)
        assert not any(s in text for s in ("SECRET", "private", "IMG_1", ".jpg"))
        assert summarize_problems(tmp_path / "missing") == []

    def test_names_of_files(self, tmp_path):
        """Only names of files, never whole paths or the text of messages."""
        issues = tmp_path / "iMessage/mac/messages/issues"
        issues.mkdir(parents=True)
        text = {"content": "SECRET", "text": "SECRET", "caption": "SECRET"}
        gone = "Media file not found in filesystem"
        report = {
            "processor_name": "P",
            "export_directory": "/private/export",
            "failed_matching": {
                "orphaned_media": [
                    {"reason": gone, "file_path": "/private/export/chat/1.jpg"},
                    {"reason": gone, "file_path": "/private/elsewhere/2.jpg"},
                    {"reason": "Voice message", "file_path": "/private/export/v.m4a"},
                ],
                "orphaned_metadata": [
                    {"reason": gone, "metadata_entry": text, "context": text},
                    {
                        "reason": gone,
                        "metadata_entry": {**text, "filename": "x.jpg"},
                        "context": {**text, "expected_path": "~/Library/ab/3.jpg"},
                    },
                    {"reason": gone, "metadata_entry": {"attachment": "C:\\a\\4.jpg"}},
                    {"reason": gone, "metadata_entry": "SECRET", "context": None},
                ],
            },
            "failed_processing": [
                {"reason": gone, "file_path": str(issues.parent / "5.jpg"), "metadata": text}
            ],
            "export_failures": [{"reason": gone, "error_details": "SECRET"}],
        }
        (issues / "failure-report.json").write_text(json.dumps(report))
        assert list_problem_files(tmp_path, describe_reason(gone)) == (
            ["2.jpg", "3.jpg", "4.jpg", "5.jpg", "chat/1.jpg"],
            2,
        )
        assert list_problem_files(tmp_path / "missing", OTHER) == ([], 0)

    def test_files_that_were_set_aside(self, tmp_path):
        def report(folder, processor, *entries, name="failure-report.json"):
            issues = tmp_path / folder / "issues"
            issues.mkdir(parents=True, exist_ok=True)
            content = {"processor_name": processor, "failed_processing": entries}
            (issues / name).write_text(json.dumps(content))

        moved = {"moved_to": "issues/failed-processing/x"}
        missing = {"move_error": "Source file not found"}
        report(
            "iMessage/mac/messages",
            "iMessage",
            {"file_path": "a", "reason": "format_error", "context": moved},
            {"file_path": "b", "reason": "format_error", "context": moved},
            # The same file with a second problem
            {"file_path": "b", "reason": "overlay_corrupt", "context": missing},
            {"file_path": "c", "reason": "exif_target_missing", "context": missing},
            # Still in its place, so it is uploaded
            {"file_path": "d", "reason": "format_error", "context": {"move_error": "x"}},
        )
        entry = {"file_path": "a", "reason": "format_error", "context": moved}
        report("iMessage/mac/messages", "iMessage", entry, name="failure-report__b.json")
        report("Discord/me/messages", "Discord")
        assert count_set_aside(tmp_path) == {"iMessage": 4}
        assert count_set_aside(tmp_path / "missing") == {}

    def test_every_reason_in_the_code_is_known(self):
        found = set()
        for folder in ("processors", "common/media"):
            for path in (ROOT / folder).rglob("*.py"):
                found |= set(
                    re.findall(
                        r'\breason=f?"([^"]+)"|add_\w+\([^)]*?reason_code="(\w+)"',
                        path.read_text(),
                    )
                )
        reasons = {a or b for a, b in found}
        assert len(reasons) > 15
        assert [r for r in reasons if describe_reason(r) == OTHER] == []

    def test_videos_that_cannot_be_read_have_a_text_of_their_own(self):
        reasons = (
            "Media file not referenced in iMessage database",
            "Unreadable video not referenced in iMessage database",
        )
        texts = {describe_reason(reason) for reason in reasons}
        assert len(texts) == 2 and OTHER not in texts


def test_environment_of_this_process_is_never_a_run(monkeypatch):
    monkeypatch.setitem(os.environ, "MEMORIA_RUN_ID", RUN)
    assert os.getpid() not in [p.pid for p in processes.find_processes(RUN)]


def test_albums_of_an_export(tmp_path):
    names = ["imessage-mac-20251202", "instagram-alexrivera-20251007"]
    folder = ExportFolder(copy_sample_exports(tmp_path / "exports", names))
    (tmp_path / "exports/pictures").mkdir()
    assert folder.albums(names[0]) == ["iMessage/mac"]
    assert folder.albums(names[1]) == [
        f"Instagram/alexrivera/{service}"
        for service in (
            *("messages", "posts", "archived_posts"),
            *("profile", "stories", "reels", "other"),
        )
    ]
    assert folder.albums("pictures") == []
