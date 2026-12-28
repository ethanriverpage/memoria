"""Details of real exports that used to be imported wrongly. All data is made up."""

import json
import sqlite3

import pytest

from viewer.db.connection import close_pool, get_connection, init_database, init_pool
from viewer.db.enums import MessageType, SystemAction
from viewer.pipeline.coordinator import ImportCoordinator
from viewer.processors.google_chat import GoogleChatProcessor
from viewer.processors.imessage import (
    IMessageProcessor,
    decode_attributed_body,
)
from viewer.processors.snapchat import SnapchatProcessor
from viewer.processors.types import NormalizedConversation, NormalizedMessage


def extract(processor, path):
    """Return the conversations and messages of an export."""
    items = list(processor.extract(path))
    return (
        [i for i in items if isinstance(i, NormalizedConversation)],
        [i for i in items if isinstance(i, NormalizedMessage)],
    )


# iMessage


def add_imessage(export, guid, **values):
    row = {
        "guid": guid,
        "date": 695000000000000000,
        "is_from_me": 0,
        "handle_id": 1,
        "service": "iMessage",
        **values,
    }
    with sqlite3.connect(export / "chat.db") as conn:
        cursor = conn.execute(
            f"INSERT INTO message ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            list(row.values()),
        )
        conn.execute("INSERT INTO chat_message_join VALUES (1, ?)", (cursor.lastrowid,))


@pytest.fixture
def imessage_export(mock_imessage_export):
    with sqlite3.connect(mock_imessage_export / "chat.db") as conn:
        conn.execute("ALTER TABLE message ADD COLUMN group_action_type INTEGER")
        conn.execute("ALTER TABLE message ADD COLUMN group_title TEXT")
        conn.execute("INSERT INTO handle VALUES (2, '+15550001111')")
    return mock_imessage_export


@pytest.mark.parametrize(
    "item_type, group_action, action",
    [
        (1, 0, SystemAction.PARTICIPANT_ADDED),
        (1, 1, SystemAction.PARTICIPANT_REMOVED),
        (2, 0, SystemAction.NAME_CHANGED),
        (3, 0, SystemAction.PARTICIPANT_LEFT),
        (3, 1, SystemAction.PHOTO_CHANGED),
    ],
)
def test_imessage_group_events(imessage_export, item_type, group_action, action):
    add_imessage(
        imessage_export, "event", item_type=item_type, group_action_type=group_action
    )
    _, messages = extract(IMessageProcessor(), imessage_export)
    event = next(m for m in messages if m.platform_id == "event")
    assert (event.message_type, event.system_action) == (MessageType.SYSTEM, action)


def test_imessage_group_events_say_who_and_what(imessage_export):
    add_imessage(imessage_export, "add", item_type=1, group_action_type=0, other_handle=2)
    add_imessage(imessage_export, "name", item_type=2, group_title="Hiking")
    _, messages = extract(IMessageProcessor(), imessage_export)
    by_id = {m.platform_id: m for m in messages}
    assert by_id["add"].sender_identifier == "+15551234567"
    assert by_id["add"].raw_metadata["target_identifier"] == "+15550001111"
    assert by_id["name"].raw_metadata["new_name"] == "Hiking"


@pytest.mark.parametrize("length", [5, 127, 128, 200, 255, 256, 384, 5000, 70000])
def test_imessage_attributed_body_lengths(length):
    if length < 0x80:
        prefix = bytes([length])
    elif length < 0x10000:
        prefix = b"\x81" + length.to_bytes(2, "little")
    else:
        prefix = b"\x82" + length.to_bytes(4, "little")
    blob = b"\x04\x0bstreamtyped" + b"\x01+" + prefix + b"x" * length + b"\x86"
    assert decode_attributed_body(blob)[0] == "x" * length


def test_imessage_keeps_messages_flagged_empty_that_have_text(imessage_export):
    blob = b"\x04\x0bstreamtyped\x01+\x05hello\x86"
    add_imessage(imessage_export, "body", is_empty=1, attributedBody=blob)
    add_imessage(imessage_export, "nothing", is_empty=1)
    _, messages = extract(IMessageProcessor(), imessage_export)
    assert {m.platform_id: m.text for m in messages}.get("body") == "hello"
    assert "nothing" not in {m.platform_id for m in messages}


# Snapchat


def write_snapchat(path, chats, snaps=None):
    folder = path / "json"
    folder.mkdir(parents=True)
    (folder / "chat_history.json").write_text(json.dumps(chats))
    if snaps is not None:
        (folder / "snap_history.json").write_text(json.dumps(snaps))
    return path


def snap(sender, me=False, **values):
    return {
        "From": sender,
        "Media Type": "TEXT",
        "Created": "2024-01-02 03:04:05 UTC",
        "Content": "hi",
        "IsSender": me,
        "Created(microseconds)": 1704164645000,
        **values,
    }


def test_snapchat_conversation_in_both_files_is_one(tmp_path):
    export = write_snapchat(
        tmp_path / "snap",
        {"friend": [snap("friend")]},
        {"friend": [snap("owner", me=True, **{"Media Type": "IMAGE"})]},
    )
    conversations, messages = extract(SnapchatProcessor(), export)
    assert len(conversations) == 1
    assert conversations[0].participant_identifiers == ["friend", "owner"]
    assert [m.is_from_me for m in messages] == [False, True]


def test_snapchat_group_without_title(tmp_path):
    chats = {"some-key": [snap("ann"), snap("bob"), snap("owner", me=True)]}
    conversations, _ = extract(
        SnapchatProcessor(), write_snapchat(tmp_path / "snap", chats)
    )
    assert conversations[0].is_group


def test_snapchat_null_fields_do_not_lose_the_message(tmp_path):
    chats = {"ann": [snap("ann", **{"Media Type": None, "Created(microseconds)": None})]}
    _, messages = extract(SnapchatProcessor(), write_snapchat(tmp_path / "snap", chats))
    assert len(messages) == 1
    assert messages[0].timestamp.year == 2024


# Google Chat


def write_google_chat(path, folder, members, messages):
    group = path / "Google Chat" / "Groups" / folder
    group.mkdir(parents=True)
    (group / "group_info.json").write_text(
        json.dumps({"members": [{"email": m, "name": m.split("@")[0]} for m in members]})
    )
    (group / "messages.json").write_text(json.dumps({"messages": messages}))
    return path


def chat(**values):
    return {
        "creator": {"name": "ann", "email": "ann@example.com"},
        "created_date": "Thursday, November 3, 2016 at 11:59:50\u202fAM UTC",
        "text": "hi",
        **values,
    }


def test_google_chat_narrow_space_in_date(tmp_path):
    export = write_google_chat(tmp_path / "g", "DM 1", ["ann@example.com"], [chat()])
    _, messages = extract(GoogleChatProcessor(), export)
    assert messages[0].timestamp.isoformat() == "2016-11-03T11:59:50+00:00"


def test_google_chat_unnamed_chat_between_several_people_is_a_group(tmp_path):
    members = ["ann@example.com", "bob@example.com", "me@example.com"]
    export = write_google_chat(tmp_path / "g", "DM 1", members, [chat()])
    conversations, _ = extract(GoogleChatProcessor(), export)
    assert conversations[0].is_group


def test_google_chat_messages_without_ids_or_senders_are_kept(tmp_path):
    messages = [chat(text="one"), chat(text="two", creator=None)]
    export = write_google_chat(tmp_path / "g", "DM 1", ["ann@example.com"], messages)
    first = [m.platform_id for m in extract(GoogleChatProcessor(), export)[1]]
    again = [m.platform_id for m in extract(GoogleChatProcessor(), export)[1]]
    assert len(set(first)) == 2
    assert first == again


# The whole import


@pytest.fixture
def import_root(tmp_path):
    root = tmp_path / "import"
    chats = {
        # An entry listed twice, to the same millisecond, is one message
        "ann_lee": [snap("ann_lee"), snap("ann_lee"), snap("owner", me=True)],
        "long": [snap("long", **{"Content": str(n), "Created(microseconds)": 1704164645000 + n}) for n in range(5)],
    }
    write_snapchat(root / "snapchat" / "owner", chats)
    write_google_chat(
        root / "google" / "owner", "DM 1", ["ann@example.com"], [chat(message_id="1")]
    )
    # Two people with the same full name are merged
    (root / "contacts.vcf").write_text(
        "".join(
            f"BEGIN:VCARD\nVERSION:3.0\nFN:Ann Marie Lee\nEMAIL:{name}@example.com\nEND:VCARD\n"
            for name in ("ann", "annlee")
        )
    )
    init_database(tmp_path / "test.db")
    init_pool(max_size=2)
    yield root
    close_pool()


def test_importing_twice_adds_nothing(import_root):
    first = ImportCoordinator(import_root=import_root).run()
    second = ImportCoordinator(import_root=import_root).run()
    assert (first.messages_added, first.messages_failed) == (8, 0)
    assert (second.messages_added, second.messages_failed) == (0, 0)
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 8


def test_merges_made_by_an_import_say_so(import_root):
    coordinator = ImportCoordinator(import_root=import_root)
    coordinator.run()
    with get_connection() as conn:
        triggers = {r[0] for r in conn.execute("SELECT triggered_by FROM merge_history")}
    assert triggers == {"import"}
