"""Whole runs with --events-file, on the synthetic exports."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.helpers.cli_runs import KEY, REPO_ROOT, run

EXPORTS = REPO_ROOT / "fixtures/exports"
NAMES = [
    "google-alexrivera-20251007",
    "imessage-iph13p-20251101",
    "imessage-mac-20251202",
    "snapchat-alexrivera-20240610",
]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool"),
]


@pytest.fixture
def originals(tmp_path) -> Path:
    for name in NAMES:
        shutil.copytree(EXPORTS / name, tmp_path / "in" / name)
    return tmp_path / "in"


def of_type(events, type_):
    return [e for e in events if e["type"] == type_]


def check_common(events):
    """Check what holds for the events of every completed run."""
    assert events[0]["type"] == "run_started"
    assert events[-1]["type"] == "run_finished"
    assert len({e["run_id"] for e in events}) == 1

    def key(e):
        return e["export"], e["processor"]

    started = [key(e) for e in of_type(events, "processor_started")]
    finished = [key(e) for e in of_type(events, "processor_finished")]
    assert sorted(started, key=str) == sorted(finished, key=str)
    assert len(set(started)) == len(started)


def check_private(raw: str):
    """No file names, contacts or message text of the samples may show up."""
    files = [
        p for name in NAMES for p in (EXPORTS / name).rglob("*") if p.is_file()
    ]
    names = {p.name for p in files}
    # Without the extension too, but not words such as "contacts"
    names |= {p.stem for p in files if any(c.isdigit() for c in p.stem)}
    assert [name for name in names if name in raw] == []
    contacts = set()
    for vcf in EXPORTS.rglob("contacts.vcf"):
        for line in vcf.read_text().splitlines():
            if line.startswith("FN:"):
                contacts.add(line[3:].strip())
    assert contacts
    assert [name for name in contacts if name in raw] == []
    assert KEY not in raw


@pytest.mark.parametrize("dedup", ["false", "true"])
@pytest.mark.parametrize("parallel", [False, True])
def test_multiple_exports(tmp_path, originals, dedup, parallel):
    code, events, raw, output = run(
        tmp_path,
        "--originals",
        str(originals),
        *(["--parallel"] if parallel else []),
        CROSS_PROCESSOR_DEDUP=dedup,
        MEMORIA_PROCESSES="3",
    )
    assert code == 0, output[-3000:]
    check_common(events)
    check_private(raw)
    assert events[0]["exports"] == NAMES
    assert events[-1]["status"] == "succeeded"

    finished = of_type(events, "processor_finished")
    assert {e["processor"] for e in finished} == {
        "Google Photos",
        "Google Chat",
        "Google Voice",
        "iMessage",
        "Snapchat Memories",
    }
    assert all(e["status"] == "succeeded" for e in finished)
    progress = of_type(events, "progress")
    assert progress
    assert all(e["total"] is None or e["done"] <= e["total"] for e in progress)
    assert not of_type(events, "warning")


def test_upload_events(tmp_path, originals):
    code, events, raw, output = run(
        tmp_path, "--originals", str(originals), "--no-skip-uploaded", upload=True
    )
    assert code == 0, output[-3000:]
    check_common(events)
    check_private(raw)
    started = of_type(events, "upload_started")
    finished = of_type(events, "upload_finished")
    albums = {e["album"]: e["status"] for e in finished}
    assert albums["Google/alexrivera/photos"] == "succeeded"
    assert len(started) == len(finished) == len(albums)
    assert all(e["files"] > 0 for e in finished)

    code, events, raw, output = run(
        tmp_path,
        "--originals",
        str(originals),
        "--no-skip-uploaded",
        upload=True,
        CONSOLIDATE_EXPORTS="no",
    )
    last = events[-1]
    # A failed upload doesn't change the exit code, but the events tell
    assert (code, last["status"]) == (0, "succeeded")
    assert last["uploads_failed"] == 2
    assert KEY not in raw


def test_upload_events_from_the_upload_thread(tmp_path, originals):
    code, events, raw, output = run(
        tmp_path,
        "--originals",
        str(originals),
        "--parallel",
        "--no-skip-uploaded",
        upload=True,
        MEMORIA_PROCESSES="3",
    )
    assert code == 0, output[-3000:]
    check_common(events)
    # The fake Immich command refuses the album of the combined iMessage exports
    assert events[-1]["uploads_failed"] == 1
    finished = of_type(events, "upload_finished")
    assert events[-1]["uploads_succeeded"] == len(finished) - 1
    assert KEY not in raw


def test_unwritable_events_file_does_not_stop_the_run(tmp_path):
    export = tmp_path / "in" / NAMES[-1]
    shutil.copytree(EXPORTS / NAMES[-1], export)
    (tmp_path / "events.jsonl").mkdir()  # A folder is in the way
    path = tmp_path / "events.jsonl"
    env = {**os.environ, "PREPROCESSING_DIR": str(tmp_path / "pre")}
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "memoria.py"), str(export), "--skip-upload"]
        + ["-o", str(tmp_path / "out"), "--events-file", str(path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0
    assert "The run continues" in " ".join(result.stdout.split())
    assert any((tmp_path / "out").rglob("*.jpg"))
