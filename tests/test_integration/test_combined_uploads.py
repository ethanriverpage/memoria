"""Uploads of iMessage exports that are processed together."""

import os
import shutil

import pytest

from common.runs import RunOptions, execute_run
from common.runs import runner, uploads
from processors.imessage.processor import IMessageProcessor
from tests.helpers.cli_runs import KEY, run
from tests.helpers.sample_exports import copy_sample_exports

IMESSAGE = ["imessage-iph13p-20251101", "imessage-mac-20251202"]
SNAPCHAT = "snapchat-alexrivera-20240610"
ALBUM = "iMessage/iph13p"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool"),
]


class ListEvents:
    enabled = True

    def __init__(self):
        self.events = []

    def emit(self, type, **fields):
        self.events.append({"type": type, **fields})

    def of_type(self, type_):
        return [e for e in self.events if e["type"] == type_]


@pytest.fixture
def exports(tmp_path):
    return copy_sample_exports(tmp_path / "in", IMESSAGE)


@pytest.fixture
def execute(tmp_path, exports, monkeypatch):
    """Run in this process and return (result, events, uploads, tagged albums)."""
    for name in list(os.environ):
        if name.startswith(("IMMICH", "MEMORIA", "CROSS_", "CONSOLIDATE")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("PREPROCESSING_DIR", str(tmp_path / "pre"))
    monkeypatch.setattr(runner, "check_immich_cli", lambda: True)
    monkeypatch.setattr(runner, "verify_auth", lambda url, key: True)

    def execute(rc=0, output=True, **options):
        uploaded, tagged = [], []

        def fake_upload(path, album, **kwargs):
            files = [p for p in runner.Path(path).rglob("*.*") if p.is_file()]
            assert files, "nothing to upload yet"
            uploaded.append((album, path))
            return rc

        def fake_tag(upload_path, album_name, **kwargs):
            tagged.append(album_name)
            return {"iMessage": 1}

        monkeypatch.setattr(uploads, "immich_upload", fake_upload)
        for module in (uploads, runner):
            monkeypatch.setattr(
                module, "apply_platform_tags_for_upload_target", fake_tag
            )
        monkeypatch.setattr(
            "common.runs.exports.apply_platform_tags_for_upload_target", fake_tag
        )
        events = ListEvents()
        result = execute_run(
            RunOptions(
                originals=str(exports),
                output=str(tmp_path / "out") if output else None,
                immich_url="http://127.0.0.1:9",
                immich_key=KEY,
                skip_uploaded=False,  # There is no server that could be asked
                **options,
            ),
            events,
        )
        return result, events, uploaded, tagged

    return execute


def test_uploads_and_tags_once(execute, tmp_path):
    result, events, uploaded, tagged = execute()
    path = tmp_path / "out/imessage_consolidated/messages"
    assert uploaded == [(ALBUM, str(path))]
    assert tagged == [ALBUM]
    assert (result.ok, result.uploads_succeeded, result.uploads_failed) == (True, 1, 0)
    assert events.of_type("warning") == []


def test_with_a_processor_filter(execute, tmp_path):
    _, _, uploaded, _ = execute(processor="iMessage")
    assert uploaded == [(ALBUM, str(tmp_path / "out/messages"))]


def test_skip_upload(execute):
    result, events, uploaded, tagged = execute(skip_upload=True)
    assert (result.ok, uploaded, tagged) == (True, [], [])
    assert events.of_type("warning") == []


def test_failed_upload_is_counted_but_not_repeated(execute):
    result, events, uploaded, tagged = execute(rc=3)
    assert [album for album, _ in uploaded] == [ALBUM]
    assert tagged == []
    assert (result.ok, result.uploads_failed) == (True, 1)
    assert [e["status"] for e in events.of_type("upload_finished")] == ["failed"]


@pytest.mark.parametrize("error", [False, True])
def test_falls_back_to_one_upload_per_export(execute, monkeypatch, error):
    original = IMessageProcessor.process_consolidated

    def fail(input_dirs, *args, **kwargs):
        if len(input_dirs) == 1:  # Single exports are processed this way too
            return original(input_dirs, *args, **kwargs)
        if error:
            raise OSError("no space")
        return False

    monkeypatch.setattr(IMessageProcessor, "process_consolidated", fail)
    result, events, uploaded, _ = execute()
    assert sorted(album for album, _ in uploaded) == [ALBUM, "iMessage/mac"]
    assert not any("consolidated" in path for _, path in uploaded)
    assert [e["code"] for e in events.of_type("warning")] == ["consolidation_failed"]


def test_warns_if_nothing_is_uploaded(execute, monkeypatch, tmp_path):
    # Without an output folder, the location of the files isn't known
    monkeypatch.setattr(
        IMessageProcessor, "process_consolidated", lambda *args, **kwargs: True
    )
    _, events, uploaded, _ = execute(output=False)
    assert uploaded == []
    (warning,) = events.of_type("warning")
    assert warning["code"] == "upload_not_attempted"
    assert warning["exports"] == IMESSAGE


@pytest.mark.parametrize("dedup", ["false", "true"])
@pytest.mark.parametrize(
    ("files", "code"), [(0, "no_upload_targets"), (1, "upload_not_attempted")]
)
def test_warns_about_an_export_without_an_album(
    execute, monkeypatch, tmp_path, dedup, files, code
):
    monkeypatch.setenv("CROSS_PROCESSOR_DEDUP", dedup)
    monkeypatch.setenv("DEDUP_DATABASE_PATH", str(tmp_path / "dedup.db"))
    monkeypatch.setenv("CONSOLIDATE_EXPORTS", "false")
    for module in ("common.runs.exports", "common.upload.targets"):
        monkeypatch.setattr(f"{module}.build_upload_targets", lambda *args: [])
    monkeypatch.setattr(uploads.Uploader, "_count_files", staticmethod(lambda p: files))
    _, events, uploaded, _ = execute()
    assert uploaded == []
    warnings = [e for e in events.of_type("warning") if e.get("export")]
    assert [(e["code"], e["export"]) for e in warnings] == [(code, n) for n in IMESSAGE]


def test_parallel(tmp_path, exports):
    copy_sample_exports(exports, [SNAPCHAT, "google-alexrivera-20251007"])
    code, events, _, output = run(
        tmp_path,
        "--originals",
        str(exports),
        "--parallel",
        "--no-skip-uploaded",
        upload=True,
        MEMORIA_PROCESSES="2",
    )
    assert code == 0, output[-3000:]
    albums = [e["album"] for e in events if e["type"] == "upload_finished"]
    assert albums.count(ALBUM) == 1
    assert not any(a.startswith("iMessage/mac") for a in albums)
    # The fake Immich command refuses iMessage albums
    assert events[-1]["uploads_failed"] == 1
    assert events[-1]["uploads_succeeded"] == len(albums) - 1 > 0
