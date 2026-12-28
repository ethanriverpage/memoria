"""--find-copies and the default of --skip-uploaded, with a fake Immich."""

import shutil

import pytest

from tests.helpers.media import picture, write_tags
from tests.test_integration.test_skip_uploaded_cli import (  # noqa: F401
    immich,
    memoria,
    start,
    uploads,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool"),
]


@pytest.fixture
def outputs(tmp_path):
    """The same post in two exports of an account."""
    folders = []
    for year, seconds in (("2021", "41"), ("2022", "00")):
        folder = tmp_path / "out" / year / "Instagram/x/posts"
        path = picture(folder / f"{year}.jpg", 1, progressive=year == "2022")
        write_tags(path, f"-DateTimeOriginal=2021:07:25 12:30:{seconds}")
        folders.append(tmp_path / "out" / year)
    return folders


def test_copies_are_skipped_by_default(outputs, immich, memoria):  # noqa: F811
    immich.reads_details = True
    assert uploads(memoria("--upload-only", outputs[0])) == {
        "Instagram/x/posts": ("succeeded", 1, 0, 0)
    }
    assert uploads(memoria("--upload-only", outputs[1])) == {
        "Instagram/x/posts": ("succeeded", 0, 1, 0)
    }
    assert immich.names() == ["2021.jpg"]


def test_find_and_move_copies(tmp_path, outputs, immich, memoria, start):  # noqa: F811
    immich.reads_details = True
    for output in outputs:
        memoria("--upload-only", output, "--no-skip-uploaded")
    assert len(immich.assets) == 2
    writes = len(immich.writes())
    events = memoria("--find-copies", tmp_path / "out")
    assert events[0]["mode"] == "find_copies" and events[-1]["succeeded"] == 1
    assert len(immich.writes()) == writes
    memoria("--find-copies", tmp_path / "out", "--move-to-trash", 3, code=1)
    assert len(immich.writes()) == writes
    found = memoria("--find-copies", tmp_path / "out", "--move-to-trash", 1)[-2]
    assert (found["type"], found["moved"]) == ("copies_found", 1)
    assert (
        immich.find("2022.jpg")["isTrashed"]
        and not immich.find("2021.jpg")["isTrashed"]
    )


@pytest.mark.parametrize(
    "args",
    [
        ["--move-to-trash", "3"],
        ["--find-copies", "x", "--move-to-trash", "0"],
        ["--find-copies", "x", "--check-uploaded", "x"],
        ["--find-copies", "x", "--upload-only", "x"],
    ],
)
def test_wrong_options(start, args):  # noqa: F811
    process = start(*args)
    process.communicate(timeout=60)
    assert process.returncode == 2
