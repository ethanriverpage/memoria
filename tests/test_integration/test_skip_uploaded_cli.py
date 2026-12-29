"""--skip-uploaded and --remember-uploaded with sample exports and a fake Immich."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time

import pytest

from common.upload.media_hash import read_media
from tests.helpers.cli_runs import REPO_ROOT
from tests.helpers.fake_immich import KEY, FakeImmich
from tests.helpers.media import copy_with_details, picture
from tests.helpers.sample_exports import copy_sample_exports

PHONE, MAC = "imessage-iph13p-20251101", "imessage-mac-20251202"
OLD, NEW = "instagram-alexrivera-20221116", "instagram-alexrivera-20251007"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool"),
]


@pytest.fixture
def immich(tmp_path):
    with FakeImmich(tmp_path) as server:
        yield server


@pytest.fixture
def start(tmp_path, immich):
    """Start memoria. Its events end up in events()."""

    def start(*args, **extra):
        dropped = ("IMMICH", "MEMORIA", "DEDUP", "CROSS_", "CONSOLIDATE")
        env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
        env |= immich.environment() | extra
        env.setdefault("PREPROCESSING_DIR", str(tmp_path / "pre"))
        command = [sys.executable, str(REPO_ROOT / "memoria.py"), *map(str, args)]
        return subprocess.Popen(
            [*command, "--events-file", str(tmp_path / "events.jsonl")],
            cwd=tmp_path,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            # Tests that run in the background ignore Ctrl+C, and so would memoria
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler),
        )

    return start


@pytest.fixture
def memoria(start, tmp_path):
    """Run memoria and return its new events."""

    def memoria(*args, code=0, **extra):
        path = tmp_path / "events.jsonl"
        seen = len(path.read_text().splitlines()) if path.exists() else 0
        process = start(*args, **extra)
        output, _ = process.communicate(timeout=120)
        assert process.returncode == code, output
        raw = path.read_text()
        assert KEY not in raw + output
        return [json.loads(line) for line in raw.splitlines()[seen:]]

    return memoria


def uploads(events):
    return {
        e["album"]: (e["status"], e["new"], e["already_uploaded"], e["in_trash"])
        for e in events
        if e["type"] == "upload_finished"
    }


def media_in(path):
    files = [
        p
        for p in path.rglob("*.*")
        if p.is_file() and "issues" not in p.parts and not p.name.startswith(".")
        and p.suffix != ".caf"  # Immich doesn't take these
    ]
    return {m.hash for m in read_media(files, show_progress=False).values()}


@pytest.mark.parametrize(
    "order, shared", [((PHONE, MAC), 76), ((MAC, PHONE), 76), ((OLD, NEW), 94), ((NEW, OLD), 94)]
)
def test_overlapping_exports_in_either_order(tmp_path, immich, memoria, order, shared):
    copy_sample_exports(tmp_path / "in", order)
    found = []
    for name in order:
        output = tmp_path / "out" / name
        events = memoria(tmp_path / "in" / name, "-o", output, "--skip-uploaded")
        found.append(uploads(events))
        assert {status for status, *_ in found[-1].values()} == {"succeeded"}
    media = [media_in(tmp_path / "out" / name) for name in order]
    assert len(media[0] & media[1]) == shared

    # Every photo is there once
    assert len(immich.assets) == len(media[0] | media[1])
    assert sum(new for _, new, *_ in found[1].values()) == len(media[1] - media[0])
    # and in the albums of both exports
    if PHONE in order:
        assert immich.album("iMessage/iph13p") == immich.album("iMessage/mac")
        assert len(immich.album("iMessage/mac")) == 76
        assert immich.tagged("iMessage") == immich.album("iMessage/mac")
    else:  # Both exports have the same albums
        in_albums = set().union(*(a["assets"] for a in immich.albums.values()))
        assert in_albums == set(immich.assets) == immich.tagged("Instagram")


@pytest.mark.parametrize("mode", ["combined", "one by one", "parallel", "dedup"])
def test_every_kind_of_run(tmp_path, immich, memoria, mode):
    copy_sample_exports(tmp_path / "in", (PHONE, MAC))
    args, extra = [], {}
    if mode != "combined":
        extra["CONSOLIDATE_EXPORTS"] = "false"
    if mode == "parallel":
        args.append("--parallel")
        extra["MEMORIA_PROCESSES"] = "2"
    if mode == "dedup":
        extra["CROSS_PROCESSOR_DEDUP"] = "true"
        extra["DEDUP_DATABASE_PATH"] = str(tmp_path / "dedup.db")
    events = memoria(
        *("--originals", tmp_path / "in", "-o", tmp_path / "out", "--skip-uploaded"),
        *args,
        **extra,
    )
    found = uploads(events)
    assert found and {status for status, *_ in found.values()} == {"succeeded"}
    assert len(immich.assets) == sum(new for _, new, *_ in found.values()) == 76
    if mode in ("one by one", "parallel"):
        assert sorted(new for _, new, *_ in found.values()) == [0, 76]
        assert immich.album("iMessage/iph13p") == immich.album("iMessage/mac")
    before = len(immich.commands)
    if mode in ("one by one", "dedup"):
        events = memoria("--upload-only", tmp_path / "out", "--skip-uploaded")
        assert all(new == 0 for _, new, *_ in uploads(events).values())
        assert len(immich.commands) == before


def test_remember_then_upload_another_backup(tmp_path, immich, memoria):
    """The first backup was uploaded before memoria could remember."""
    copy_sample_exports(tmp_path / "in", (PHONE, MAC))
    first, second = tmp_path / "first", tmp_path / "second"
    events = memoria(tmp_path / "in" / PHONE, "-o", first, "--no-skip-uploaded")
    assert "new" not in [e for e in events if e["type"] == "upload_finished"][0]
    assert len(immich.commands) == 1
    (by_hand,) = (first / "iMessage/iph13p/messages/issues").rglob("*.MOV")
    immich.upload(by_hand.name, by_hand.read_bytes())
    immich.requests.clear()
    events = memoria("--remember-uploaded", first)
    assert immich.writes() == [] and len(immich.commands) == 1
    assert events[0]["mode"] == "remember_uploaded"
    last = events[-1]
    assert (last["unit"], last["succeeded"]) == ("file", 77) == ("file", len(immich.assets))
    found = uploads(memoria(tmp_path / "in" / MAC, "-o", second, "--skip-uploaded"))
    assert found == {"iMessage/mac": ("succeeded", 0, 76, 0)}


@pytest.fixture
def two_outputs(tmp_path):
    """Processed output of two devices with the same 40 photos."""
    for i in range(40):
        photo = picture(tmp_path / f"1/iMessage/a/messages/{i}.jpg", i)
        copy_with_details(photo, tmp_path / f"2/iMessage/b/messages/{i}.jpg")
    return tmp_path / "1", tmp_path / "2"


def test_two_runs_at_the_same_time(immich, start, two_outputs):
    runs = [start("--upload-only", path, "--skip-uploaded") for path in two_outputs]
    for run in runs:
        output, _ = run.communicate(timeout=60)
        assert run.returncode == 0, output
    assert len(immich.assets) == 40
    assert len(immich.commands) == 1
    assert immich.album("iMessage/a") == immich.album("iMessage/b")


def test_killed_upload(tmp_path, immich, start, memoria, two_outputs):
    """Another backup comes next, so checksums alone would not help."""
    run = start("--upload-only", two_outputs[0], "--skip-uploaded")
    end = time.monotonic() + 30
    while len(immich.assets) < 5 and time.monotonic() < end:
        time.sleep(0.005)
    os.killpg(run.pid, signal.SIGKILL)
    run.communicate()
    arrived = len(immich.assets)
    assert arrived >= 5
    found = uploads(memoria("--upload-only", two_outputs[1], "--skip-uploaded"))
    assert found == {"iMessage/b": ("succeeded", 40 - arrived, arrived, 0)}
    assert len(immich.assets) == 40


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGKILL])
def test_interrupted_remember_uploaded(tmp_path, immich, start, memoria, number):
    for i in range(1, 1201):
        path = tmp_path / f"out/iMessage/a/messages/{i}.bmp"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%d" % i)
        immich.upload(path.name, path.read_bytes())
    batches = []

    def stop(method, path):
        if path == "/assets/bulk-upload-check":
            batches.append(path)
            if len(batches) == 2:
                os.killpg(run.pid, number)
                time.sleep(0.5)

    immich.fail = stop
    run = start("--remember-uploaded", tmp_path / "out")
    output, _ = run.communicate(timeout=60)
    if number == signal.SIGINT:
        assert run.returncode == 130
        assert "Traceback" not in output and "Stopped" in output
        events = (tmp_path / "events.jsonl").read_text().splitlines()
        assert json.loads(events[-1])["status"] == "interrupted"
    else:
        assert run.returncode != 0
    immich.fail = lambda *_: None
    assert memoria("--remember-uploaded", tmp_path / "out")[-1]["succeeded"] == 1200
    assert immich.writes() == []


def test_the_command_is_the_same_without_the_option(tmp_path, immich, memoria, two_outputs):
    options = ("--upload-only", two_outputs[0], "--no-skip-uploaded")
    memoria(*options, IMMICH_TAG_PLATFORMS="false")
    folder = str(two_outputs[0] / "iMessage/a/messages")
    assert immich.commands == [
        ["upload", "-A", "iMessage/a", "-c", "4", "--skip-hash", "--recursive"]
        + ["--ignore", "{issues/**,**/*matching/**}", folder]
    ]
    # and nothing else happens
    assert {path for _, path in immich.requests} <= {"/assets", "/albums"} | {
        f"/albums/{i}/assets" for i in immich.albums
    }
    assert not os.path.exists(os.environ["UPLOAD_DATABASE_PATH"])


@pytest.mark.parametrize(
    "patterns", [None, "**/issues/**,**/*matching/**", "**/issues/**"]
)
def test_ignored_folders_without_the_option(immich, memoria, two_outputs, patterns):
    """The tool only keeps the last --ignore."""
    folder = two_outputs[0] / "iMessage/a/messages"
    for i, name in enumerate(
        ("issues/failed-processing/set-aside.jpg", "needs_matching/unmatched.jpg")
    ):
        picture(folder / name, 90 + i)
    extra = {"IMMICH_IGNORE_PATTERNS": patterns} if patterns else {}
    memoria("--upload-only", two_outputs[0], "--no-skip-uploaded", **extra)
    assert immich.commands[0].count("--ignore") == 1
    assert "set-aside.jpg" not in immich.names()
    assert ("unmatched.jpg" in immich.names()) == (patterns == "**/issues/**")
    assert len(immich.assets) == 40 + (patterns == "**/issues/**")


@pytest.mark.parametrize("mode", ["--remember-uploaded", "--check-uploaded"])
@pytest.mark.parametrize("option", ["--skip-upload", "--originals=x", "--upload-only=x"])
def test_comparing_stands_alone(start, option, mode):
    run = start(mode, ".", option)
    output, _ = run.communicate(timeout=60)
    assert run.returncode == 2 and "only takes a folder" in output
