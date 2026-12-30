"""Photos in several exports say which chat they were sent in, as messages do."""

import json

import pytest

from common.dedup.description import (
    SourceEntry,
    build_messages_description,
    get_platform_service,
)
from common.media.exiftool import _get_description_for_file
from processors.discord.processor import DiscordProcessor
from processors.google_chat.processor import GoogleChatProcessor
from processors.google_voice.processor import GoogleVoiceProcessor
from processors.imessage import processor as imessage
from processors.instagram_messages.processor import InstagramMessagesProcessor
from processors.snapchat_messages import processor as snapchat

IMESSAGE, SNAPCHAT = imessage.IMessageProcessor, snapchat.SnapchatMessagesProcessor
WHEN = "2021-01-02T03:04:05Z"


def in_chat(kind, title, id="c1"):
    """Return the fields with which iMessage and Snapchat describe a chat."""
    return {
        "conversation_type": kind,
        "conversation_title": title,
        "conversation_id": id,
    }


def catalog(tmp_path, processor, conversation, message, **metadata):
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"photo")
    message = {
        "media_files": ["a.jpg"],
        "source_paths": {"a.jpg": str(photo)},
        **message,
    }
    metadata = {
        "export_info": {
            "export_path": str(tmp_path),
            "export_username": "jane",
            "processed_date": "2024-06-01",
        },
        "file_hashes": {"a.jpg": "abc"},
        "conversations": {"c1": {**conversation, "messages": [message]}},
        **metadata,
    }
    (tmp_path / "metadata.json").write_text(json.dumps(metadata))
    return list(processor.build_catalog(str(tmp_path)))


@pytest.mark.parametrize(
    "name, processor, conversation, message, expected",
    [
        (
            "Discord",
            DiscordProcessor,
            {"type": "dm", "title": "Direct Message with friend#0"},
            {"sender": None},  # Only the owner has no name
            '+Discord/jane: me in "DM with friend": "Hi"',
        ),
        (
            "Discord",
            DiscordProcessor,
            {"type": "server", "title": "general in Club", "guild_name": "Club"},
            {},
            '+Discord/jane: Ann Lee in "#general in Club": "Hi"',
        ),
        (
            "Google Chat",
            GoogleChatProcessor,
            {"conversation_name": "DM with Ann Lee"},
            {},
            '+././chat: Ann Lee in "DM with Ann Lee"',
        ),
        (
            "Google Voice",
            GoogleVoiceProcessor,
            {"conversation_name": "Ann Lee", "conversation_type": "dm"},
            {},
            '+././voice: Ann Lee in "DM with Ann Lee"',
        ),
        (
            "Google Voice",
            GoogleVoiceProcessor,
            {"conversation_name": "Trip", "conversation_type": "group"},
            {},
            '+././voice: Ann Lee in "Trip"',
        ),
        (
            "iMessage",
            IMESSAGE,
            {"type": "dm", "title": "Ann Lee"},
            in_chat("dm", "Ann Lee"),
            '+iMessage/jane: Ann Lee in "DM with Ann Lee": "Hi"',
        ),
        (
            "iMessage",
            IMESSAGE,
            {"type": "group", "title": "Trip"},
            in_chat("group", "Trip"),
            '+iMessage/jane: Ann Lee in "Trip": "Hi"',
        ),
        (
            "Instagram Messages",
            InstagramMessagesProcessor,
            {"conversation_title": "Ann Lee"},
            {},
            '+Instagram/jane/messages: Ann Lee in "Ann Lee": "Hi"',
        ),
        (
            "Snapchat Messages",
            SNAPCHAT,
            {"type": "dm", "title": "Ann Lee"},
            in_chat("dm", "Ann Lee", "ann_lee"),
            '+Snapchat/jane/messages: Ann Lee in "DM with ann_lee": "Hi"',
        ),
        (
            "Snapchat Messages",
            SNAPCHAT,
            {"type": "group", "title": "Trip"},
            in_chat("group", "Trip"),
            '+Snapchat/jane/messages: Ann Lee in "Trip": "Hi"',
        ),
    ],
)
def test_combined_line(tmp_path, name, processor, conversation, message, expected):
    created = "created" if processor in (IMESSAGE, SNAPCHAT) else "timestamp"
    sent = {"sender": "Ann Lee", "content": "Hi", created: WHEN, **message}
    [entry] = catalog(tmp_path, processor, conversation, sent)
    assert entry["metadata"]["timestamp"] == WHEN
    manifest = {
        "duplicates": {
            "abc": {
                "primary": {
                    "processor": "Google Photos",
                    "context": {"username": "jane"},
                },
                "secondary": [{"processor": name, "context": entry["metadata"]}],
                "merged_metadata": {"timestamp": WHEN},
            }
        }
    }
    photos = "Source: Google/jane/photos"
    combined = _get_description_for_file(photos, manifest, "abc", "Google Photos")
    assert combined == f"{photos}&#xa;{expected}"


@pytest.mark.parametrize(
    "name, processor, describe",
    [
        ("iMessage", IMESSAGE, imessage._build_description),
        ("Snapchat Messages", SNAPCHAT, snapchat._build_description),
    ],
)
def test_photo_that_was_sent_several_times(tmp_path, name, processor, describe):
    """The first message describes it, like in the processor's own description."""
    first = {"sender": "Ann", "content": "Hi", **in_chat("dm", "Ann", "ann")}
    second = {"sender": "Bo", "content": None, **in_chat("group", "Trip", "c2")}
    message = {"messages": [first, second], "primary_created": WHEN}
    [entry] = catalog(tmp_path, processor, {"type": "dm"}, message)
    found = entry["metadata"]
    assert found["timestamp"] == WHEN
    platform, service = get_platform_service(name)
    fields = {key: found[key] for key in ("sender", "conversation", "content")}
    line = build_messages_description(
        [SourceEntry(platform, "jane", service or "", **fields)]
    )
    own = describe(message, "jane")
    assert own.split("&#xa;")[1] == line.split("&#xa;")[1]


def test_media_without_a_message(tmp_path):
    lost = tmp_path / "lost.jpg"
    lost.write_bytes(b"lost")
    unmatched = {"filename": "lost.jpg", "source_path": str(lost), "timestamp": WHEN}
    entries = catalog(
        tmp_path, SNAPCHAT, {}, in_chat("dm", "Ann"), unmatched_media=[unmatched]
    )
    [entry] = [e for e in entries if e["relative_path"] == "lost.jpg"]
    assert entry["metadata"] == {"timestamp": WHEN, "username": "jane"}
