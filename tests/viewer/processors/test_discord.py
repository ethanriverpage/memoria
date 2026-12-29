"""Tests for reading Discord packages."""

import json

import pytest

from tests.helpers.sample_exports import SAMPLES
from viewer.db.enums import MessageType
from viewer.processors.discord import DiscordProcessor
from viewer.processors.types import NormalizedConversation, NormalizedMessage

LINK = "https://cdn.discordapp.com/attachments/1/2/{}?ex=1&hm=2"


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content), encoding="utf-8")


@pytest.fixture
def export(tmp_path):
    path = tmp_path / "discord-old-20240101"
    write(
        path / "Account/user.json",
        {"id": "9", "username": "alexrivera", "global_name": "Alex"},
    )
    write(path / "Messages/index.json", {})
    return path


def add(export, channel, listed, messages=None, **fields):
    index = export / "Messages/index.json"
    write(index, {**json.loads(index.read_text()), channel: listed})
    write(export / f"Messages/c{channel}/channel.json", {"id": channel, **fields})
    if messages is None:
        messages = [message(int(channel) * 100, "hi")]
    write(export / f"Messages/c{channel}/messages.json", messages)


def message(id, text="", attachments="", time="2024-03-01 12:30:00"):
    return {"ID": id, "Timestamp": time, "Contents": text, "Attachments": attachments}


def extract(export):
    found = {}
    for record in DiscordProcessor().extract(export):
        if isinstance(record, NormalizedConversation):
            current = found.setdefault(record.platform_id, (record, []))
        else:
            assert isinstance(record, NormalizedMessage)
            assert record.conversation_id == current[0].platform_id
            current[1].append(record)
    return found


def test_sample():
    export = next(SAMPLES.glob("discord-*"))
    processor = DiscordProcessor()
    assert processor.detect(export) == (True, 1.0)
    assert processor.get_me_identity(export).identifier == "alexrivera"
    messages = [m for _, group in extract(export).values() for m in group]
    assert 0 < len(messages) <= processor.estimate_count(export)
    assert all(m.is_from_me and m.sender_identifier == "alexrivera" for m in messages)
    assert len({m.generate_canonical_id() for m in messages}) == len(messages)


@pytest.mark.parametrize(
    ("name", "username"),
    [
        ("Direct Message with blake#0", "blake"),
        ("Direct Message with blake#1234", "blake#1234"),
        ("Direct Message with Unknown Participant", "unknown-5"),
        (None, "unknown-5"),
    ],
)
def test_direct_messages(export, name, username):
    add(export, "1", name, type="DM", recipients=["5", "9"])
    conversation = extract(export)["1"][0]
    assert not conversation.is_group
    assert conversation.participant_identifiers == [username]


def test_names_of_channels(export):
    add(export, "1", "general in Club", type="GUILD_TEXT", name="general", guild={"id": "7", "name": "Club"})
    add(export, "2", "None", type="GROUP_DM", recipients=["5", "6", "9"])
    add(export, "3", "Unknown channel")
    conversations = [conversation for conversation, _ in extract(export).values()]
    assert [c.name for c in conversations] == ["general in Club", "Group chat", "Unknown channel"]
    assert all(c.is_group for c in conversations)


def test_messages(export):
    add(export, "1", "x", [
        message(1, "two\nlines"),
        message(2),  # Joining a server
        message(3, "", f"{LINK.format('a.png')} {LINK.format('b%20c.mp4')}"),
        message(4, "hi", time="2024-03-01 12:30:00.123000+00:00"),
        {"Contents": "no ID"},
    ])
    text, media, last = extract(export)["1"][1]
    assert (text.text, text.message_type) == ("two\nlines", MessageType.TEXT)
    assert text.timestamp.isoformat() == "2024-03-01T12:30:00+00:00"
    assert (media.text, media.message_type) == (None, MessageType.MEDIA)
    assert [a.original_filename for a in media.attachments] == ["a.png", "b c.mp4"]
    assert not any(a.exists() for a in media.attachments)
    assert last.timestamp.microsecond == 123000


@pytest.mark.parametrize(
    "link", ["file:///etc/passwd", LINK.format("..%2F..%2F..%2Fsecret"), LINK.format("..%5C..%5Cx"), "x", "/"]
)
def test_links_never_lead_out_of_the_export(export, link):
    add(export, "1", "x", [message(1, "", link)])
    (attachment,) = extract(export)["1"][1][0].attachments
    assert ".." not in attachment.source_path.parts
    assert export / "Messages/c1/attachments" in attachment.source_path.parents


def test_without_account(export):
    (export / "Account/user.json").unlink()
    add(export, "1", "x")
    assert DiscordProcessor().get_me_identity(export).identifier == "old"
    assert len(extract(export)) == 1


def test_broken_files(export):
    add(export, "1", "x")
    add(export, "2", "y")
    (export / "Messages/c1/messages.json").write_text("{")
    (export / "Messages/c2/channel.json").write_text("[]")
    assert list(extract(export)) == ["2"]
