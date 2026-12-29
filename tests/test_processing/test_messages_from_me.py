"""Messages that the owner of an export sent have "me" as the sender."""

import json

import pytest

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
