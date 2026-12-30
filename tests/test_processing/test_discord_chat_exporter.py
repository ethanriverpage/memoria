"""Processing the files of DiscordChatExporter. Everything in them is made up."""

import json
import logging
import shutil
import subprocess

import pytest
from PIL import Image

from common.upload.details import merge_descriptions
from processors.discord.processor import DiscordProcessor

LINK = "https://cdn.discordapp.com/attachments/1/{}/a.png?ex=1&is=2&hm=3"
ALEX = {"id": "9", "name": "alexrivera", "discriminator": "0000", "nickname": "Alex"}
BLAKE = {"id": "5", "name": "blake", "discriminator": "0000", "nickname": "Blake B"}
CLUB = {"id": "2", "type": "GuildTextChat", "channel": "general", "guild": "Club"}
RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)

needs_tools = pytest.mark.skipif(
    not (shutil.which("exiftool") and shutil.which("ffmpeg")),
    reason="exiftool or ffmpeg not installed",
)


@pytest.fixture
def export(tmp_path):
    folder = tmp_path / "discord-alexrivera-20261229"
    folder.mkdir()
    return folder


def picture(path, color):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), color).save(path)
    return path


def attachment(id, url=None, name="a.png"):
    return {"id": str(id), "url": url or LINK.format(id), "fileName": name}


def message(id, author, *attachments, content="", **fields):
    return {
        "id": str(id),
        "type": "Default",
        "timestamp": "2024-03-01T20:30:00.1234567-05:00",  # The next day in UTC
        "content": content,
        "author": author,
        "attachments": list(attachments),
        **fields,
    }


def write(
    folder,
    name,
    *messages,
    id="1",
    type="DirectTextChat",
    channel="Blake B",
    guild="Direct Messages",
):
    data = {
        "guild": {"id": "0", "name": guild},
        "channel": {"id": id, "type": type, "name": channel},
        "messages": messages,
        "messageCount": len(messages),
    }
    path = folder / f"{name}.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def write_package(folder, url, content="look"):
    """Write a data package from Discord, with one message of the owner."""
    chat = folder / "Messages/c1"
    chat.mkdir(parents=True)
    index = {"1": "Direct Message with blake#0"}
    (chat.parent / "index.json").write_text(json.dumps(index))
    (chat / "channel.json").write_text('{"id": "1", "type": "DM"}')
    item = {
        "ID": 1,
        "Timestamp": "2024-03-02 01:30:00",
        "Contents": content,
        "Attachments": url,
    }
    (chat / "messages.json").write_text(json.dumps([item]))


def preprocess(folder):
    """Returns metadata.json, or None if the export was refused."""
    cache = folder.parent / f"cache-{folder.name}"
    if not DiscordProcessor.preprocess(str(folder), str(cache), threads=1):
        return None
    return json.loads((cache / "metadata.json").read_text())


def process(folder, output):
    """Returns the details of each file in the output, by its name."""
    assert DiscordProcessor.detect(folder)
    assert DiscordProcessor.needs_preprocessing(str(folder))
    assert preprocess(folder)
    cache = folder.parent / f"cache-{folder.name}"
    assert DiscordProcessor.process(str(cache), str(output), threads=1)
    tags = ["-ImageDescription", "-DateTimeOriginal", "-PreservedFileName"]
    done = subprocess.run(
        ["exiftool", "-j", *tags, "-r", "-ext", "png", str(output)],
        capture_output=True,
        text=True,
    )
    return {
        file["SourceFile"].rsplit("/", 1)[1]: file
        for file in json.loads(done.stdout or "[]")
    }


def messages_of(metadata):
    return [m for c in metadata["conversations"].values() for m in c["messages"]]


@needs_tools
def test_photos_of_both_sides(export, tmp_path):
    # Different photos can have the same name in the folders of two chats
    picture(export / "a.json_Files/a-01234.png", RED)
    picture(export / "a.json_Files/b-01234.png", GREEN)
    picture(export / "b.json_Files/a-01234.png", BLUE)
    write(
        export,
        "a",
        message(1, ALEX, attachment(1, "a.json_Files/a-01234.png"), content="mine"),
        message(2, BLAKE, attachment(2, "a.json_Files\\b-01234.png"), content="hers"),
        message(3, BLAKE, content="no photo"),
    )
    shared = attachment(3, "b.json_Files/a-01234.png")
    write(export, "b", message(4, BLAKE, shared), **CLUB)

    files = process(export, tmp_path / "output")

    assert {
        file["PreservedFileName"]: file["ImageDescription"] for file in files.values()
    } == {
        "1_a.png": 'Source: Discord/alexrivera\n  - me in "DM with blake": "mine"',
        "2_a.png": 'Source: Discord/alexrivera\n  - blake in "DM with blake": "hers"',
        "4_a.png": 'Source: Discord/alexrivera\n  - blake in "#general in Club"',
    }
    assert {f["DateTimeOriginal"][:19] for f in files.values()} == {
        "2024:03:02 01:30:00"
    }


@needs_tools
def test_photo_of_a_data_package_is_recognized(export, tmp_path):
    """Also in another run. The file has the same name, and there is one message."""
    package = tmp_path / "discord-alexrivera-20240101"
    original = picture(tmp_path / "cdn/attachments/1/7/a.png", RED)
    write_package(package, original.as_uri())
    before = process(package, tmp_path / "output")
    assert len(before) == 1

    shutil.copy(original, export / "a-01234.png")
    write(
        export,
        "a",
        message(1, ALEX, attachment(7, "a-01234.png"), content="look"),
    )
    # Blake never wrote here, so take the username from another part
    write(export, "a [part 2]", message(2, BLAKE, content="nice"))
    after = process(export, tmp_path / "output")

    assert after == before
    (old,), (new,) = before.values(), after.values()
    merged = merge_descriptions(old["ImageDescription"], [new["ImageDescription"]])
    assert merged == old["ImageDescription"]


def test_data_package_in_the_same_folder(export, tmp_path):
    """What is there already isn't downloaded, and the rest is."""
    other = picture(tmp_path / "cdn/attachments/1/8/b.png", GREEN)
    picture(export / "a.png", RED)
    write_package(export, f"{LINK.format(7)} {other.as_uri()}")
    write(
        export,
        "a",
        message(1, ALEX, attachment(7, "a.png"), content="look"),
        message(2, BLAKE, content="nice"),
    )

    metadata = preprocess(export)

    assert metadata["export_info"]["downloads_successful"] == 1
    assert metadata["export_info"]["downloads_failed"] == 0
    assert list(metadata["conversations"]) == ["1"]
    messages = messages_of(metadata)
    assert [m["media_files"] for m in messages] == [["1_a.png"], ["1_b.png"]]
    assert [m["sender"] for m in messages] == ["me", "me"]


def test_links_are_counted_and_not_opened(export, caplog, monkeypatch):
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("opened a link"))
    picture(export / "a.png", RED)
    # An earlier export of the same chat, without the files
    write(export, "a", message(1, BLAKE, attachment(1)))
    write(
        export,
        "b",
        message(1, BLAKE, attachment(1, "a.png")),
        message(2, BLAKE, attachment(2), attachment(3), attachment(4, name="a.pdf")),
    )
    with caplog.at_level(logging.WARNING):
        metadata = preprocess(export)
    assert metadata["export_info"]["links_skipped"] == 2
    assert "Skipped 2 photos" in caplog.text
    assert [m["media_files"] for m in messages_of(metadata)] == [["1_a.png"]]


def test_same_photo_in_two_messages(export):
    for name in ("a.png", "b.png"):
        picture(export / name, RED)
    forwarded = {"content": "from Cam", "attachments": [attachment(2, "b.png")]}
    write(
        export,
        "a",
        message(1, ALEX, attachment(1, "a.png")),
        message(2, BLAKE, forwardedMessage=forwarded),
    )
    metadata = preprocess(export)
    first, second = messages_of(metadata)
    assert first["source_paths"] == second["source_paths"]
    assert (second["sender"], second["content"]) == ("blake", "from Cam")
    assert metadata["export_info"]["duplicate_files"] == 1


def test_missing_files_are_reported(export):
    (export.parent / "secret.png").write_bytes(b"x")
    write(
        export,
        "a",
        message(1, BLAKE, attachment(1, "gone.png"), attachment(2, "../secret.png")),
    )
    assert preprocess(export)["conversations"] == {}
    cache = export.parent / f"cache-{export.name}"
    report = json.loads((cache / "issues/failure-report.json").read_text())
    assert "gone.png" not in json.dumps(report)  # Only names that Discord knows
    assert json.dumps(report).count("Attachment file not found in filesystem") >= 2


def test_unusable_exports_are_refused(export, caplog):
    path = write(export, "a", message(1, ALEX), message(2, BLAKE))
    renamed = export.rename(export.with_name("discord-somebody-20261229"))
    assert preprocess(renamed) is None
    assert "isn't one of the two people" in caplog.text

    path = renamed / path.name
    path.write_text(path.read_text()[:-20])
    assert preprocess(renamed) is None
    assert "incomplete" in caplog.text
