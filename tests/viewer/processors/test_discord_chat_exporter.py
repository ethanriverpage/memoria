"""Tests for reading JSON files of DiscordChatExporter. Everything in them is made up."""

import json

import pytest

from viewer.db.enums import MessageType
from viewer.pipeline.coordinator import ImportCoordinator
from viewer.processors.discord import DiscordProcessor
from viewer.processors.types import NormalizedConversation

LINK = "https://cdn.discordapp.com/attachments/1/2/a.png?ex=1&is=2&hm=3"


def user(id, name, nickname=None, discriminator="0000", bot=False):
    return {
        "id": id, "name": name, "discriminator": discriminator,
        "nickname": nickname or name, "color": None, "isBot": bot, "roles": [],
        "avatarUrl": "https://cdn.discordapp.com/embed/avatars/0.png",
    }


ALEX = user("9", "alexrivera", "Alex")
BLAKE = user("5", "blake", "Blake B")
CAM = user("6", "cam", "Cam")


def message(id, author, content="", type="Default", **fields):
    return {
        "id": str(id), "type": type, "timestamp": "2024-03-01T07:30:00.1234567-05:00",
        "timestampEdited": None, "callEndedTimestamp": None, "isPinned": False,
        "content": content, "author": author, "attachments": [], "embeds": [],
        "stickers": [], "reactions": [], "mentions": [], "inlineEmojis": [], **fields,
    }


def file(id, name, url=LINK):
    return {"id": str(id), "url": url, "fileName": name, "fileSizeBytes": 3}


def write(folder, name, messages, id="1", type="DirectTextChat", channel="Blake B", guild="Direct Messages"):
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "guild": {"id": "0", "name": guild, "iconUrl": "x"},
        "channel": {
            "id": id, "type": type, "categoryId": None, "category": None,
            "name": channel, "topic": None,
        },
        "dateRange": {"after": None, "before": None},
        "exportedAt": "2026-12-29T00:00:00+00:00",
        "messages": messages,
        "messageCount": len(messages),
    }
    path = folder / f"{name}.json"
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def export(tmp_path):
    return tmp_path / "import" / "discord-alexrivera-20261229"


def extract(export):
    conversations, messages = {}, []
    for record in DiscordProcessor().extract(export):
        if isinstance(record, NormalizedConversation):
            conversations.setdefault(record.platform_id, record)
        else:
            assert record.conversation_id in conversations
            messages.append(record)
    return conversations, messages


def test_direct_chat_has_both_sides(export):
    write(export, "chat", [message(1, ALEX, "hi"), message(2, BLAKE, "hello", "Reply")])
    processor = DiscordProcessor()
    assert processor.detect(export) == (True, 1.0)
    assert processor.estimate_count(export) == 2
    conversations, (mine, theirs) = extract(export)
    assert not conversations["1"].is_group
    assert conversations["1"].participant_identifiers == ["blake"]
    assert conversations["1"].participant_display_names == {"blake": "Blake B"}
    assert (mine.is_from_me, mine.sender_identifier, mine.text) == (True, "alexrivera", "hi")
    assert (theirs.is_from_me, theirs.sender_identifier) == (False, "blake")
    assert theirs.generate_canonical_id() == "discord:2"
    assert theirs.timestamp.isoformat() == "2024-03-01T12:30:00.123456+00:00"


def test_other_json_is_not_detected(export):
    export.mkdir(parents=True)
    for name, content in {"a": "{}", "b": "[]", "c": "", "d": '{"guild": "x"}'}.items():
        (export / f"{name}.json").write_text(content)
    assert DiscordProcessor().detect(export) == (False, 0.0)


def test_partner_is_found_in_any_part(export):
    write(export, "chat", [message(1, ALEX, "hi")])
    write(export, "chat [part 2]", [message(2, BLAKE, "hello")])
    conversations, messages = extract(export)
    assert conversations["1"].participant_identifiers == ["blake"]
    assert len(messages) == 2


def test_partner_who_never_wrote(export):
    write(export, "chat", [message(1, ALEX, "hi")])
    conversation = extract(export)[0]["1"]
    assert conversation.participant_display_names == {"unknown-1": "Blake B"}


def test_groups_and_channels(export):
    write(export, "a", [message(1, CAM, "x")], "1", "DirectGroupTextChat", "Trip")
    write(export, "b", [message(2, CAM, "x")], "2", "GuildTextChat", "general", "Club")
    write(export, "c", [], "3", "GuildTextChat", "empty", "Club")
    conversations, _ = extract(export)
    assert {c.name for c in conversations.values()} == {"Trip", "general in Club"}
    assert all(c.is_group for c in conversations.values())


@pytest.mark.parametrize("folder", ["discord-somebody-20261229", "downloads"])
def test_owner_must_be_known(tmp_path, folder):
    write(tmp_path / folder, "chat", [message(1, ALEX, "hi"), message(2, BLAKE, "hi")])
    with pytest.raises(ValueError, match="discord-USERNAME-YYYYMMDD"):
        extract(tmp_path / folder)


def test_incomplete_file_is_refused(export):
    path = write(export, "chat", [message(1, ALEX, "hi")])
    path.write_text(path.read_text()[:-40])
    with pytest.raises(ValueError, match="incomplete"):
        extract(export)


def test_people_with_special_names(export):
    write(export, "a", [
        message(1, user("7", "Alexrivera", discriminator="0420"), "old name of mine"),
        message(2, user("8", "dana", discriminator="1234"), "old name"),
        message(3, user("10", "alexrivera", "Alex", bot=True), "webhook"),
        message(4, user("11", "Helper", discriminator="4876", bot=True), "bot"),
    ], type="GuildTextChat")
    messages = extract(export)[1]
    assert [m.sender_identifier for m in messages] == [
        "alexrivera", "dana#1234", "bot-10", "helper#4876"
    ]
    assert [m.is_from_me for m in messages] == [True, False, False, False]


def test_attachments(export):
    files = export / "chat.json_Files"
    files.mkdir(parents=True)
    (files / "a-0123.png").write_bytes(b"abc")
    (files / "wave-0123.png").write_bytes(b"abc")
    sticker = {"id": "3", "name": "wave", "format": "Png", "sourceUrl": "chat.json_Files/wave-0123.png"}
    write(export, "chat", [
        message(1, BLAKE, attachments=[file(1, "a.png", "chat.json_Files/a-0123.png")]),
        message(2, BLAKE, attachments=[file(1, "a.png", "chat.json_Files\\a-0123.png")]),
        message(3, BLAKE, "look", attachments=[file(4, "a.png")]),
        message(4, BLAKE, stickers=[sticker]),
        message(5, BLAKE, stickers=[{**sticker, "format": "Lottie"}]),
    ])
    local, windows, link, picture, animation = extract(export)[1]
    for m in (local, windows):
        assert m.message_type == MessageType.MEDIA
        assert m.attachments[0].source_path.read_bytes() == b"abc"
        assert m.attachments[0].original_filename == "a.png"
    assert link.text == "look" and not link.attachments[0].exists()
    assert picture.message_type == MessageType.STICKER
    assert picture.attachments[0].original_filename == "wave.png"
    assert picture.attachments[0].exists()
    assert animation.text == "Sticker: wave"


@pytest.mark.parametrize("url", ["../../secret.txt", "/etc/hosts", "..\\..\\secret.txt", "file:///etc/hosts", ""])
def test_files_never_come_from_outside(export, url):
    write(export, "chat", [message(1, BLAKE, attachments=[file(1, "../../secret.txt", url)])])
    (export.parent.parent / "secret.txt").write_text("x")
    (attachment,) = extract(export)[1][0].attachments
    assert attachment.source_path == export / "attachments" / "1" / "secret.txt"
    assert not attachment.exists()


def test_other_kinds_of_messages(export):
    forwarded = {"timestamp": "2024-01-01T00:00:00+00:00", "content": "from elsewhere",
                 "attachments": [file(1, "a.png")], "embeds": [], "stickers": []}
    write(export, "chat", [
        message(1, BLAKE, "Started a call that lasted 5 minutes.", "Call"),
        message(2, BLAKE, forwardedMessage=forwarded),
        message(3, BLAKE, embeds=[{"title": "News", "description": "Text", "url": None}]),
        message(4, BLAKE),
        {"id": "5"},
    ])
    call, forward, embed = extract(export)[1]
    assert call.message_type == MessageType.SYSTEM
    assert call.text == "Blake B started a call that lasted 5 minutes."
    assert forward.text == "from elsewhere" and len(forward.attachments) == 1
    assert embed.text == "News\nText"


def test_reactions(export):
    def reaction(id, name, *users):
        return {"emoji": {"id": id, "name": name, "code": "x"}, "count": len(users), "users": list(users)}
    write(export, "chat", [message(1, BLAKE, "hi", reactions=[
        reaction("", "👍", ALEX, BLAKE), reaction("77", "party", ALEX), {"emoji": None}
    ])])
    _, *reactions = extract(export)[1]
    assert [r.reaction_type for r in reactions] == ["emoji:👍", "emoji:👍", "emoji::party:"]
    assert [r.is_from_me for r in reactions] == [True, False, True]
    assert {r.reaction_target_id for r in reactions} == {"1"}
    assert len({r.generate_canonical_id() for r in reactions}) == 3


@pytest.fixture
def run_import(export, temp_db, monkeypatch):
    import viewer.db.connection as connection

    monkeypatch.setattr(connection, "_DATABASE_PATH", temp_db)

    def run():
        log = ImportCoordinator(import_root=export.parent).run()
        assert log.error_message is None
        assert log.messages_failed == 0
        return log

    def query(sql):
        with connection.get_connection() as conn:
            return [tuple(row) for row in conn.execute(sql)]

    return run, query


def test_import_twice(export, run_import):
    run, query = run_import
    reaction = {"emoji": {"id": "", "name": "👍"}, "count": 1, "users": [ALEX]}
    write(export, "chat", [message(1, ALEX, "hi"), message(2, BLAKE, "yo", reactions=[reaction])])
    assert run().messages_added == 3
    assert run().messages_added == 0
    assert query("SELECT reaction_target_id FROM messages WHERE message_type = 'reaction'") == [("discord:2",)]
    assert query("SELECT is_from_me FROM messages WHERE text = 'yo'") == [(0,)]
    assert query(
        "SELECT ct.display_name FROM conversations c JOIN contacts ct ON ct.id = c.contact_id"
    ) == [("Blake B",)]


def test_same_text_in_a_later_export_is_kept(export, run_import):
    run, query = run_import
    channel = {"type": "GuildTextChat", "guild": "Club"}
    write(export, "a", [message(1, CAM, "lol")], **channel)
    run()
    write(export.with_name("discord-alexrivera-20261230"), "a", [message(1, CAM, "lol"), message(2, CAM, "lol")], **channel)
    assert run().messages_added == 1
    assert query("SELECT id FROM messages ORDER BY id") == [("discord:1",), ("discord:2",)]


def test_adds_the_files_that_a_data_package_lacks(export, run_import):
    run, query = run_import
    package = export.with_name("discord-alexrivera-20240101") / "Messages"
    (package / "c1").mkdir(parents=True)
    (package / "index.json").write_text('{"1": "Direct Message with blake#0"}')
    (package / "c1/channel.json").write_text('{"id": "1", "type": "DM"}')
    (package / "c1/messages.json").write_text(json.dumps([
        {"ID": 1, "Timestamp": "2024-03-01 12:30:00", "Contents": "", "Attachments": f"{LINK} {LINK}"}
    ]))
    run()
    assert query("SELECT is_missing FROM attachments") == [(1,), (1,)]
    
    export.mkdir()
    for name in ("1.png", "2.png"):
        (export / name).write_text(name)
    write(export, "chat", [
        message(1, ALEX, attachments=[file(1, "a.png", "1.png"), file(2, "a.png", "2.png")]),
        message(2, BLAKE, "nice"),
    ])
    assert run().messages_added == 1
    paths = query("SELECT source_path FROM attachments WHERE NOT is_missing ORDER BY rowid")
    assert paths == [(str(export / "1.png"),), (str(export / "2.png"),)]
    # Both exports are of the same chat with the same person
    assert query("SELECT COUNT(*) FROM conversations") == [(1,)]
    assert query("SELECT COUNT(*) FROM contacts WHERE NOT is_me") == [(1,)]
