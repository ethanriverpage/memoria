"""A file sent in several messages must be written once, with every caption."""

import json
import shutil
import subprocess

import pytest

from processors.discord import processor as discord
from processors.google_chat import processor as google_chat
from processors.google_voice import processor as google_voice
from processors.instagram_messages import processor as instagram_messages
from tests.fixtures.media_samples import write_media_file

pytestmark = pytest.mark.skipif(
    shutil.which("exiftool") is None, reason="exiftool not installed"
)

LATER = "2021-03-05 12:00:00 UTC"
EARLIER = "2021-01-02 12:00:00 UTC"

# module, export_info, name key, first and second conversation, expected captions
CASES = {
    "google_chat": (
        google_chat,
        {"platform": "Google", "service": "chat"},
        {"conversation_name": "DM with Sam"},
        {"conversation_name": "DM with Kim"},
        ['Alex in "DM with Kim"', 'Alex in "DM with Sam"'],
    ),
    "google_voice": (
        google_voice,
        {"platform": "Google", "service": "voice"},
        {"conversation_name": "Sam"},
        {"conversation_name": "Kim"},
        ['Alex in "DM with Kim"', 'Alex in "DM with Sam"'],
    ),
    "instagram_messages": (
        instagram_messages,
        {"platform": "Instagram", "service": "messages"},
        {"conversation_title": "Sam"},
        {"conversation_title": "Kim"},
        ['Alex in "Kim": "second"', 'Alex in "Sam": "first"'],
    ),
    "discord": (
        discord,
        {"platform": "Discord"},
        {"type": "dm", "title": "Direct Message with sam#0"},
        {"type": "dm", "title": "Direct Message with kim#0"},
        ['Alex in "DM with kim": "second"', 'Alex in "DM with sam": "first"'],
    ),
}


def message(path, timestamp, content):
    return {
        "id": content,
        "sender": "Alex",
        "timestamp": timestamp,
        "content": content,
        "media_files": ["photo.jpg"],
        "source_paths": {"photo.jpg": str(path)},
    }


def run(tmp_path, name, first_messages, second_messages, hashes=None):
    """Process two conversations and return the details of the files written."""
    module, info, first, second, _ = CASES[name]
    conversations = [
        {**first, "id": "1", "messages": first_messages},
        {**second, "id": "2", "messages": second_messages},
    ]
    working, output = tmp_path / "working", tmp_path / "output"
    working.mkdir()
    (working / "metadata.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "export_info": {
                    **info,
                    "export_path": str(tmp_path),
                    "export_username": "alex",
                    "processed_date": "2021-04-01",
                },
                "conversations": (
                    {c["id"]: c for c in conversations}
                    if name == "discord"
                    else conversations
                ),
                "file_hashes": {"photo.jpg": "abc123"} if hashes is None else hashes,
            }
        )
    )
    assert module.process_logic(str(working), str(output), threads=1)
    tags = ["-ImageDescription", "-DateTimeOriginal"]
    result = subprocess.run(
        ["exiftool", "-j", *tags, "-r", "-ext", "jpg", str(output)],
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout or "[]")


@pytest.mark.parametrize("name", CASES)
def test_file_in_two_conversations_is_written_once(tmp_path, name):
    a, b = (write_media_file(tmp_path / d / "photo.jpg") for d in ("a", "b"))

    files = run(
        tmp_path, name, [message(a, LATER, "first")], [message(b, EARLIER, "second")]
    )

    assert len(files) == 1
    lines = files[0]["ImageDescription"].splitlines()
    assert lines[0].startswith("Source: ")
    assert [line.strip().removeprefix("- ") for line in lines[1:]] == CASES[name][4]
    assert files[0]["DateTimeOriginal"].startswith("2021:01:02")


@pytest.mark.parametrize("name", CASES)
def test_same_caption_is_listed_once(tmp_path, name):
    path = write_media_file(tmp_path / "a" / "photo.jpg")

    files = run(
        tmp_path, name, [message(path, d, "same") for d in (LATER, EARLIER)], []
    )

    assert len(files) == 1
    assert len(files[0]["ImageDescription"].splitlines()) == 2


@pytest.mark.parametrize("name", [n for n in CASES if n != "discord"])
def test_files_without_a_checksum_are_kept_apart(tmp_path, name):
    a, b = (write_media_file(tmp_path / d / "photo.jpg") for d in ("a", "b"))

    files = run(
        tmp_path,
        name,
        [message(a, LATER, "first")],
        [message(b, EARLIER, "second")],
        hashes={},
    )

    assert len(files) == 2
