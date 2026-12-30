"""Messages that the owner of an export sent have "me" as the sender."""

import json

import pytest

from common.processing.occurrences import Occurrence
from processors.discord import processor as discord
from processors.google_voice import processor as google_voice
from processors.google_voice.preprocess import GoogleVoicePreprocessor
from processors.instagram_messages.preprocess import InstagramMessagesPreprocessor
from processors.snapchat_messages.preprocess import SnapchatMessagesPreprocessor
from processors.snapchat_messages.processor import _build_description

CURRENT = "personal_information/personal_information"
LEGACY = "personal_information"


def instagram_senders(
    tmp_path, senders, info, folder, name="instagram-jane_doe-20230101"
):
    export = tmp_path / name
    inbox = "your_instagram_activity/messages" if folder == CURRENT else "messages"
    chat = export / inbox / "inbox/friend_1"
    (chat / "photos").mkdir(parents=True)
    tag = "h2" if folder == CURRENT else "div"
    messages = ""
    for i, sender in enumerate(senders):
        (chat / f"photos/{i}.jpg").write_bytes(b"photo %d" % i)
        messages += (
            '<div class="pam _3-95 _2ph- _a6-g uiBoxWhite noborder">'
            f'<{tag} class="_3-95 _2pim _a6-h _a6-i">{sender}</{tag}>'
            f'<div class="_3-95 _a6-p"><img src="photos/{i}.jpg"/></div>'
            '<div class="_3-94 _a6-o">Sep 22, 2017 6:35 am</div></div>'
        )
    (chat / "message_1.html").write_text(f"<title>Friend</title>{messages}")
    if info:
        (export / folder).mkdir(parents=True)
        rows = "".join(
            f"<tr><td>{label}<div><div>{value}</div></div></td></tr>"
            for label, value in info.items()
        )
        (export / folder / "personal_information.html").write_text(
            f"<table>{rows}</table>", encoding="utf-8"
        )
    output = tmp_path / "output"
    assert InstagramMessagesPreprocessor(export, output).run()
    [conversation] = json.loads((output / "metadata.json").read_text())["conversations"]
    return [message["sender"] for message in conversation["messages"]]


@pytest.mark.parametrize("folder", [CURRENT, LEGACY])
def test_instagram_names_of_the_owner(tmp_path, folder):
    info = {"Email": "jane@example.com", "Username": "jane.new", "Name": "Jane  Doe"}
    senders = ["Jane Doe", "jane.new", "jane_doe", "JANE DOE", "Friend", "Jane Doe 2"]
    assert instagram_senders(tmp_path, senders, info, folder) == [
        *["me"] * 4,
        "Friend",
        "Jane Doe 2",
    ]


def test_instagram_without_a_name(tmp_path):
    info = {"Username": "jane_doe", "Name changes": "Friend"}
    senders = instagram_senders(tmp_path, ["jane_doe", "Friend"], info, LEGACY)
    assert senders == ["me", "Friend"]


def test_instagram_without_personal_information(tmp_path):
    senders = instagram_senders(tmp_path, ["jane_doe", "Friend"], {}, CURRENT)
    assert senders == ["me", "Friend"]


@pytest.mark.parametrize(
    "sender, is_sender, expected",
    [
        ("jane_doe", True, "me"),
        ("jane_before", True, "me"),
        ("friend", False, "friend"),
        ("jane_doe", False, "jane_doe"),
        # Missing
        ("Jane_Doe", None, "me"),
        ("friend", None, "friend"),
    ],
)
def test_snapchat(tmp_path, sender, is_sender, expected):
    export = tmp_path / "snapchat-jane_doe-20240601"
    (export / "json").mkdir(parents=True)
    (export / "chat_media").mkdir()
    (export / "chat_media/2024-04-20_b~abc.jpg").write_bytes(b"photo")
    message = {
        "From": sender,
        "Media Type": "MEDIA",
        "Created": "2024-04-20 01:29:22 UTC",
        "Conversation Title": None,
        "Content": "Hi",
        "Media IDs": "b~abc",
    }
    if is_sender is not None:
        message["IsSender"] = is_sender
    (export / "json/chat_history.json").write_text(json.dumps({"friend": [message]}))
    output = tmp_path / "output"
    assert SnapchatMessagesPreprocessor(export, output).run()
    metadata = json.loads((output / "metadata.json").read_text())
    [conversation] = metadata["conversations"].values()
    [saved] = conversation["messages"]
    assert saved["sender"] == expected
    assert _build_description(saved, "jane_doe") == (
        "Source: Snapchat/jane_doe/messages&#xa;"
        f'  - {expected} in "DM with friend": "Hi"'
    )


def test_discord():
    conversation = {"type": "dm", "title": "Direct Message with friend#0"}
    sent = Occurrence(conversation, {"content": "Hi"}, "")
    assert discord._build_description({"occurrences": [sent]}, "jane_doe") == (
        'Source: Discord/jane_doe&#xa;  - me in "DM with friend": "Hi"'
    )


def test_google_voice(tmp_path):
    export = tmp_path / "google-jane-20240601"
    calls = export / "Voice/Calls"
    calls.mkdir(parents=True)
    stem = "Ann Lee - Text - 2021-01-01T12_00_00Z"
    messages = ""
    for i, name in enumerate(("Me", "Ann Lee"), 1):
        (calls / f"{stem}-{i}.jpg").write_bytes(b"photo %d" % i)
        messages += (
            '<div class="message">'
            f'<abbr class="dt" title="2021-01-01T12:00:0{i}.000-05:00">Jan 1</abbr>'
            '<cite class="sender vcard"><a class="tel" href="tel:+14045550123">'
            f'<span class="fn">{name}</span></a></cite>'
            f'<q></q><div><img src="{stem}-{i}" alt="MMS"/></div></div>'
        )
    (calls / f"{stem}.html").write_text(
        f"<html><head><title>Me to Ann Lee</title></head><body>{messages}</body></html>"
    )
    output = tmp_path / "output"
    assert GoogleVoicePreprocessor(export, output).run()
    metadata = json.loads((output / "metadata.json").read_text())
    [conversation] = metadata["conversations"]
    senders = [message["sender"] for message in conversation["messages"]]
    assert senders == ["me", "Ann Lee"]


@pytest.mark.parametrize(
    "sender, expected",
    [
        ("me", "me in "),
        ("Ann Lee", "Ann Lee in "),
        # Preprocessed before "me" was used
        ("jane", "me in "),
        (None, "in "),
    ],
)
def test_google_voice_description(sender, expected):
    conversation = {"conversation_name": "Ann Lee", "conversation_type": "dm"}
    sent = Occurrence(conversation, {"sender": sender}, "")
    [request] = google_voice._build_metadata_requests(
        [("a.jpg", {}, [sent], "jane", None, None)]
    )
    assert request.description.default_description == (
        f'Source: Google/jane/voice&#xa;  - {expected}"DM with Ann Lee"'
    )


@pytest.mark.parametrize(
    "processor, conversation, sender",
    [
        (
            discord.DiscordProcessor,
            {"id": "c1", "type": "dm", "title": "friend"},
            None,
        ),
        (
            google_voice.GoogleVoiceProcessor,
            {"conversation_name": "Ann Lee", "conversation_type": "dm"},
            "jane",
        ),
    ],
)
def test_catalog(tmp_path, monkeypatch, processor, conversation, sender):
    """The catalog names the sender when a photo is also in another export."""
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"photo")
    message = {"media_files": ["a.jpg"], "source_paths": {"a.jpg": str(photo)}}
    if sender:
        message["sender"] = sender
    metadata = {
        "export_info": {
            "export_path": str(tmp_path),
            "export_username": "jane",
            "processed_date": "2024-06-01",
        },
        "file_hashes": {},
        "conversations": [{**conversation, "messages": [message]}],
    }
    (tmp_path / "metadata.json").write_text(json.dumps(metadata))
    [entry] = processor.build_catalog(str(tmp_path))
    assert entry["metadata"]["sender"] == "me"
