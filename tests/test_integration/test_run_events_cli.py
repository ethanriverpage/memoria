"""Whole runs with --events-file, on the synthetic exports."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPORTS = REPO_ROOT / "fixtures/exports"
NAMES = [
    "google-alexrivera-20251007",
    "imessage-iph13p-20251101",
    "imessage-mac-20251202",
    "snapchat-alexrivera-20240610",
]
KEY = "FAKE-SECRET-KEY"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool"),
]


@pytest.fixture
def originals(tmp_path) -> Path:
    for name in NAMES:
        shutil.copytree(EXPORTS / name, tmp_path / "in" / name)
    return tmp_path / "in"


def run(tmp_path: Path, *args: str, upload: bool = False, **env_extra: str):
    """Run the command line and return (exit code, events, raw events, output)."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("IMMICH", "MEMORIA", "DEDUP", "CROSS_", "CONSOLIDATE"))
    }
    env["PREPROCESSING_DIR"] = str(tmp_path / "pre")
    if upload:
        fake = tmp_path / "bin/immich"
        fake.parent.mkdir(exist_ok=True)
        # Uploads to an iMessage album fail
        fake.write_text('#!/bin/sh\ncase "$*" in *iMessage/*) exit 3;; esac\n')
        fake.chmod(0o755)
        env["PATH"] = f"{fake.parent}:{env['PATH']}"
        env["IMMICH_INSTANCE_URL"] = "http://127.0.0.1:9"
        env["IMMICH_API_KEY"] = KEY
        env["IMMICH_TAG_PLATFORMS"] = "false"
    else:
        args += ("--skip-upload",)
    env.update(env_extra)
    path = tmp_path / "events.jsonl"
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "memoria.py"), *args]
        + ["-o", str(tmp_path / "out"), "--events-file", str(path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        stdin=subprocess.DEVNULL,
    )
    raw = path.read_text() if path.exists() else ""
    events = [json.loads(line) for line in raw.splitlines()]
    return result.returncode, events, raw, result.stdout + result.stderr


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
        tmp_path, "--originals", str(originals), upload=True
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
        tmp_path, "--originals", str(originals), upload=True, CONSOLIDATE_EXPORTS="no"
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
        upload=True,
        MEMORIA_PROCESSES="3",
    )
    assert code == 0, output[-3000:]
    check_common(events)
    assert events[-1]["uploads_succeeded"] == len(of_type(events, "upload_finished"))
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
