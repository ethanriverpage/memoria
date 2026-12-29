"""--check-uploaded with sample exports and a fake Immich."""

import json
import os
import signal
import time

import pytest

from tests.helpers.fake_immich import KEY
from tests.helpers.media import picture
from tests.helpers.sample_exports import SAMPLE_NAMES, copy_sample_exports
from tests.test_integration.test_skip_uploaded_cli import (  # noqa: F401
    immich,
    memoria,
    pytestmark,
    start,
)


def checked(events):
    return [e for e in events if e["type"] == "output_checked"]


@pytest.mark.parametrize("name", SAMPLE_NAMES)
def test_upload_then_check(tmp_path, immich, memoria, name):  # noqa: F811
    """The check looks for the files and albums that processing really uploads."""
    copy_sample_exports(tmp_path / "in", (name,))
    output = tmp_path / "out" / name
    memoria(tmp_path / "in" / name, "-o", output, "--skip-uploaded")
    immich.requests.clear()
    events = memoria("--check-uploaded", output)
    assert immich.writes() == []
    assert events[0]["mode"] == "check_uploaded" and not events[0]["upload"]
    (result,) = checked(events)
    assert result["status"] == "complete"
    assert result["found"] == result["files"] - result["unsupported"] > 0
    assert (result["not_in_album"], result["missing"]) == (0, 0)


def run(start, *args, **extra):  # noqa: F811
    process = start(*args, **extra)
    output, _ = process.communicate(timeout=120)
    assert KEY not in output and "Traceback" not in output
    return process.returncode, output


def test_exit_codes_and_missing_files(tmp_path, immich, start):  # noqa: F811
    folder = tmp_path / "out/iMessage/a/messages"
    photos = [picture(folder / f"[red]{i}.jpg", i) for i in range(3)]
    for photo in photos[:2]:
        immich.upload(photo.name, photo.read_bytes())
    code, output = run(start, "--check-uploaded", tmp_path / "out")
    assert code == 1
    assert "2 found, 1 missing" in output and ".jpg" not in output
    code, output = run(start, "--check-uploaded", tmp_path / "out", "-v")
    assert code == 1
    assert "Missing: iMessage/a/messages/[red]2.jpg" in " ".join(output.split())
    assert "[red]0.jpg" not in output.split("Not in the album")[0]
    names = tmp_path / "names.json"
    code, output = run(start, "--check-uploaded", tmp_path / "out", "--check-names", names)
    assert code == 1 and ".jpg" not in output
    found = json.loads(names.read_text())["out"]
    assert found["missing"] == ["iMessage/a/messages/[red]2.jpg"]
    assert found["unreadable"] == [] and names.stat().st_mode & 0o777 == 0o600
    assert run(start, "tests", "--check-names", names)[0] == 2
    immich.upload(photos[2].name, photos[2].read_bytes())
    assert run(start, "--check-uploaded", tmp_path / "out")[0] == 0

    code, output = run(start, "--check-uploaded", tmp_path / "out", IMMICH_API_KEY="")
    assert code == 1
    immich.fail = lambda *_: 500
    code, output = run(start, "--check-uploaded", tmp_path / "out")
    assert code == 1
    assert "couldn't check" in output and "missing" not in output
    assert run(start, "--check-uploaded", tmp_path / "gone")[0] == 1


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGKILL])
def test_interrupted(tmp_path, immich, start, number):  # noqa: F811
    picture(tmp_path / "out/iMessage/a/messages/1.jpg", 1)

    def stop(method, path):
        if path == "/assets/bulk-upload-check":
            os.killpg(process.pid, number)
            time.sleep(0.5)

    immich.fail = stop
    process = start("--check-uploaded", tmp_path / "out")
    output, _ = process.communicate(timeout=60)
    assert process.returncode == (130 if number == signal.SIGINT else -number)
    assert "Traceback" not in output
    lines = (tmp_path / "events.jsonl").read_text().splitlines()
    events = [json.loads(line) for line in lines]
    assert checked(events) == []
    if number == signal.SIGINT:
        assert events[-1]["status"] == "interrupted"
