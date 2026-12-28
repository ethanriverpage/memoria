"""Databases from before Instagram conversations were matched."""

import sqlite3
from unittest.mock import patch

import pytest

from tests.fixtures.export_tree import copy_export_fixture
from tests.helpers.instagram_exports import Chat, Msg, make_export
from tests.viewer.instagram_archive import Archive
from tests.viewer.instagram_v1 import import_with_old_version
from viewer.contacts.merger import ContactMerger
from viewer.contacts.service import ContactService
from viewer.db.connection import init_database
from viewer.locks import SITE_LOCK, database_job, file_lock
from viewer.pipeline.instagram_repair import RepairError, _Repair, repair
from viewer.repair_command import main

ME = "Sam Example"
OLD, NEW = "instagram-sam-20230101", "instagram-sam-20240401"


def old_chats():
    return [
        Chat(
            "alexrivera_1234567890",
            "Alex Rivera",
            [
                Msg(
                    "Alex Rivera",
                    "2022-05-01 10:00",
                    "Hello there",
                    reactions=[("❤", ME, None)],
                ),
                Msg(
                    ME,
                    "2022-05-01 10:01",
                    "Hi!",
                    reactions=[("❤", "Alex Rivera", "2022-05-01 11:00")],
                ),
                Msg("Alex Rivera", "2022-05-01 10:02", photos=["p1.jpg"]),
                Msg("Alex Rivera", "2022-05-01 10:02", photos=["p2.jpg"]),
                Msg("Alex Rivera", "2022-05-01 10:03", "ha"),
                Msg("Alex Rivera", "2022-05-01 10:03", "ha"),
            ],
        ),
        Chat("gone_2222222222", "Gone", [Msg("Gone", "2022-05-02 10:00", "Goodbye")]),
        Chat(
            "instagramuser_3333333333",
            "Instagram User",
            [Msg("Instagram User", "2022-05-03 10:00", "Back soon")],
        ),
        Chat(
            "trip_4444444444",
            "Trip",
            [
                Msg("Ben", "2022-05-04 10:00", "ok"),
                Msg("Cleo", "2022-05-04 10:00", "ok"),
                Msg("Cleo", "2022-05-04 10:01", "See you"),
                Msg("Cleo", "2022-05-04 10:02", "there"),
            ],
            participants=f"Ben, Cleo and {ME}",
            box="message_requests",
        ),
        Chat(
            "dana_5555555555",
            "Dana",
            [
                Msg("Dana", "2022-05-05 10:00", photos=["p3.jpg"]),
                Msg("Dana", "2022-05-05 10:01", file_missing=True),
            ],
        ),
        Chat("eve_2004", "Eve", [Msg("Eve", "2022-05-06 10:00", "No number")]),
    ]


def new_chats():
    return [
        Chat(
            "alexandrar_1234567890",
            "Alexandra R",
            [
                Msg(
                    "Alexandra R",
                    "2022-05-01 10:00",
                    "Hello there",
                    reactions=[("❤", ME, None)],
                ),
                Msg(
                    ME,
                    "2022-05-01 10:01",
                    "Hi!",
                    reactions=[("❤", "Alexandra R", "2022-05-01 11:00")],
                ),
                Msg("Alexandra R", "2022-05-01 10:02", file_missing=True),
                Msg("Alexandra R", "2022-05-01 10:02", photos=["p2.jpg"]),
                Msg("Alexandra R", "2022-05-01 10:03", "ha"),
                Msg("Alexandra R", "2022-05-01 10:03", "ha"),
                Msg("Alexandra R", "2024-02-01 09:00", "New here"),
            ],
        ),
        Chat(
            "instagramuser_2222222222",
            "Instagram User",
            [Msg("Instagram User", "2022-05-02 10:00", "Goodbye")],
        ),
        Chat("fay_3333333333", "Fay", [Msg("Fay", "2022-05-03 10:00", "Back soon")]),
        Chat(
            "beach_4444444444",
            "Beach",
            [
                Msg("Ben", "2022-05-04 10:00", "ok"),
                Msg("Cleopatra", "2022-05-04 10:00", "ok"),
                Msg("Cleopatra", "2022-05-04 10:01", "See you"),
                Msg("Cleopatra", "2022-05-04 10:02", "there"),
            ],
            participants=f"Ben, Cleopatra and {ME}",
        ),
        Chat(
            "dana_5555555555",
            "Dana",
            [
                Msg("Dana", "2022-05-05 10:00", file_missing=True),
                Msg("Dana", "2022-05-05 10:01", photos=["p4.jpg"]),
            ],
        ),
        Chat("eve_2004", "Eve", [Msg("Eve", "2022-05-06 10:00", "No number")]),
    ]


@pytest.fixture
def exports(tmp_path):
    """A database with duplicates, and the two exports they came from."""
    archive = Archive(tmp_path / "old")
    paths = [
        make_export(archive.root, OLD, old_chats()),
        make_export(archive.root, NEW, new_chats()),
    ]
    import_with_old_version(archive, *paths)
    return archive, paths


def dump(archive):
    conn = sqlite3.connect(archive.path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_same_result_as_a_new_import(tmp_path, order):
    archive = Archive(tmp_path / "old")
    paths = [
        make_export(archive.root, OLD, old_chats()),
        make_export(archive.root, NEW, new_chats()),
    ]
    import_with_old_version(archive, *(paths[i] for i in order))
    assert archive.one("SELECT COUNT(*) FROM messages") > 30  # Has duplicates
    repair(archive.path, apply=True)
    archive.check()
    repaired = archive.messages(True), archive.conversations()
    # The next imports recognize everything
    for path in (*paths, *paths):
        assert archive.run(path).messages_added == 0
    assert (archive.messages(True), archive.conversations()) == repaired
    archive.check()

    fresh = Archive(tmp_path / "fresh")  # Imports go to the newest archive
    paths = [
        make_export(fresh.root, OLD, old_chats()),
        make_export(fresh.root, NEW, new_chats()),
    ]
    for i in order:
        fresh.run(paths[i])
    fresh.check()
    assert repaired == (fresh.messages(True), fresh.conversations())


def test_what_is_repaired(exports):
    archive, _ = exports
    before = archive.one("SELECT COUNT(*) FROM messages")
    report = repair(archive.path, apply=True)
    assert report.duplicates == before - archive.one("SELECT COUNT(*) FROM messages")
    assert archive.conversations() == [
        ("1234567890", "Alexandra R", 9),
        ("2222222222", "Gone", 1),
        ("3333333333", "Fay", 1),
        ("4444444444", "Beach", 4),
        ("5555555555", "Dana", 2),
        ("eve_2004", "Eve", 1),
    ]
    # Every file is still there, at the right message
    assert [(m[0], m[3]) for m in archive.messages() if m[3]] == [
        ("2022-05-01 10:02", "p1.jpg"),
        ("2022-05-01 10:02", "p2.jpg"),
        ("2022-05-05 10:00", "p3.jpg"),
        ("2022-05-05 10:01", "p4.jpg"),
    ]
    for old, new in (("alex rivera", "alexandra r"), ("cleo", "cleopatra")):
        assert archive.contact(old) == archive.contact(new) is not None
    # Search finds each message once
    found = archive.query(
        "SELECT m.text FROM messages_fts f JOIN messages m ON m.rowid = f.rowid"
        " WHERE messages_fts MATCH 'goodbye OR hello'"
    )
    assert sorted(row[0] for row in found) == ["Goodbye", "Hello there"]
    assert (
        archive.query("SELECT name FROM sqlite_master WHERE name LIKE 'repair%'") == []
    )


def test_dry_run_changes_nothing(exports):
    archive, _ = exports
    before = dump(archive)
    planned = repair(archive.path)
    assert dump(archive) == before
    assert list(archive.path.parent.glob("*.backup*")) == []
    done = repair(archive.path, apply=True)
    planned.backup = done.backup
    assert done == planned


def test_second_run_changes_nothing(exports):
    archive, _ = exports
    before = dump(archive)
    backup = repair(archive.path, apply=True).backup
    assert backup.stat().st_mode & 0o777 == 0o600
    old = Archive.__new__(Archive)
    old.path = backup
    assert dump(old) == before

    before = dump(archive)
    assert not repair(archive.path, apply=True).needed
    assert dump(archive) == before
    assert list(archive.path.parent.glob("*.backup*")) == [backup]


@pytest.mark.parametrize("step", ["_write_names", "_write_conversation"])
def test_failure_halfway(exports, step):
    archive, _ = exports
    before = dump(archive)
    original, calls = getattr(_Repair, step), []

    def fail_later(*args):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("Power is out")
        return original(*args)

    with patch.object(_Repair, step, fail_later), pytest.raises(RuntimeError):
        repair(archive.path, apply=True)
    assert dump(archive) == before
    # The connection for imports is not left behind
    assert repair(archive.path, apply=True).needed
    archive.check()


def test_refuses_during_an_import(exports):
    archive, _ = exports
    archive.change("INSERT INTO import_log (id, status) VALUES ('now', 'running')")
    with pytest.raises(RepairError, match="import is running"):
        repair(archive.path, apply=True)


@pytest.mark.parametrize("apply", [False, True])
def test_command_refuses_during_a_run(exports, apply, capsys):
    """Runs add messages in a process of their own, also while the site is off."""
    archive, _ = exports
    before = dump(archive)
    args = ["--data", str(archive.path.parent)] + ["--apply"] * apply
    with database_job(archive.path, "import"):
        assert main(args) == 1
    assert "being changed" in capsys.readouterr().err
    assert dump(archive) == before


def test_command_refuses_while_the_site_runs(exports, capsys):
    archive, _ = exports
    before = dump(archive)
    data = archive.path.parent
    with file_lock(data / SITE_LOCK, shared=True):
        assert main(["--data", str(data), "--apply"]) == 1
    assert "Stop it first" in capsys.readouterr().err
    assert dump(archive) == before


def test_refuses_while_somebody_writes(exports):
    archive, _ = exports
    conn = sqlite3.connect(archive.path, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    with patch("viewer.pipeline.instagram_repair.LOCK_TIMEOUT", 0.1):
        with pytest.raises(RepairError, match="in use"):
            repair(archive.path)
    conn.execute("ROLLBACK")
    conn.close()


def test_import_refuses_an_old_database(exports, tmp_path):
    archive, (old, _) = exports
    init_database(archive.path)  # As the site does when it starts
    before = archive.one("SELECT COUNT(*) FROM messages")
    log = archive.run(old)
    assert log.status.value == "failed"
    assert "repair-instagram" in log.error_message
    assert archive.one("SELECT COUNT(*) FROM messages") == before


def test_other_platforms_import_into_an_old_database(exports):
    """Only Instagram has to wait for the repair."""
    archive, (old, _) = exports
    init_database(archive.path)
    chat = archive.root / "google" / "google-sam-20240401"
    chat.mkdir(parents=True)
    copy_export_fixture("google_chat", "groups_and_users", chat)
    instagram = "SELECT COUNT(*) FROM messages WHERE platform = 'instagram'"
    before = archive.one(instagram)
    log = archive.run(old, chat)
    assert log.messages_added > 0
    assert "repair-instagram" in log.error_message
    assert archive.one(instagram) == before


def test_full_reimport_needs_no_repair(exports):
    archive, paths = exports
    init_database(archive.path)
    gone = archive.contact("deleted_user:instagramuser_2222222222")
    ContactService().update_display_name(gone, "Old Friend")
    archive.run(*paths, full_reimport=True)
    assert ("2222222222", "Old Friend", 1) in archive.conversations()
    assert not repair(archive.path).needed
    archive.check()


def test_choices_of_the_user_stay(exports):
    archive, paths = exports
    init_database(archive.path)  # As the site does when it starts
    # Merged by the user, with the name of one and a number from elsewhere
    archive.change(
        "INSERT INTO contacts (id, display_name, display_name_source) VALUES ('lex', 'Lex', 'user')"
    )
    archive.change(
        """INSERT INTO contact_identities (id, contact_id, platform, identity_type, identity_value)
                      VALUES ('phone', 'lex', 'imessage', 'phone', '+15555550100')"""
    )
    ContactMerger().merge(archive.contact("alex rivera"), "lex")
    history = [tuple(r) for r in archive.query("SELECT * FROM merge_history")]
    # Two contacts that the user said are different
    cleo, cleopatra = archive.contact("cleo"), archive.contact("cleopatra")
    archive.change(
        "INSERT INTO suggested_matches (id, contact_a_id, contact_b_id, confidence, status)"
        " VALUES ('no', ?, ?, 0.9, 'rejected')",
        cleo,
        cleopatra,
    )
    # Both named by the user
    for name in ("gone", "deleted_user:instagramuser_2222222222"):
        ContactService().update_display_name(archive.contact(name), f"Mine {name[:4]}")

    repair(archive.path, apply=True)
    archive.check()
    assert archive.contact("alex rivera") == archive.contact("alexandra r") == "lex"
    assert (
        archive.one("SELECT contact_id FROM contact_identities WHERE id = 'phone'")
        == "lex"
    )
    assert archive.conversations()[0][1] == "Lex"
    assert (archive.contact("cleo"), archive.contact("cleopatra")) == (cleo, cleopatra)
    names = {r[0] for r in archive.query("SELECT display_name FROM contacts")}
    assert {"Lex", "Mine gone", "Mine dele"} <= names
    assert set(history) <= {
        tuple(r) for r in archive.query("SELECT * FROM merge_history")
    }
    for path in paths:
        assert archive.run(path).messages_added == 0


def test_reaction_targets_follow(exports):
    """Instagram has none yet, but the database can hold them."""
    archive, _ = exports
    ids = [
        r[0]
        for r in archive.query(
            "SELECT id FROM messages WHERE text = 'Hi!' ORDER BY rowid"
        )
    ]
    reaction = archive.one(
        "SELECT id FROM messages WHERE message_type = 'reaction' ORDER BY rowid"
    )
    archive.change(
        "UPDATE messages SET reaction_target_id = ? WHERE id = ?", ids[-1], reaction
    )
    repair(archive.path, apply=True)
    assert (
        archive.query(
            "SELECT t.text FROM messages r JOIN messages t ON t.id = r.reaction_target_id"
        )[0][0]
        == "Hi!"
    )


def test_export_replaced_in_the_same_folder(tmp_path):
    """Both exports have the same name, so the database knows only one."""
    archive = Archive(tmp_path / "old")
    first = make_export(archive.root, "instagram-sam", old_chats())
    import_with_old_version(archive, first)
    first.rename(tmp_path / "away")
    init_database(archive.path)
    second = make_export(archive.root, "instagram-sam", new_chats())
    import_with_old_version(archive, second)
    assert archive.one("SELECT COUNT(*) FROM exports") == 1
    repair(archive.path, apply=True)
    archive.check()
    assert ("1234567890", "Alexandra R", 9) in [
        (c[0], "Alexandra R", c[2]) for c in archive.conversations()
    ]
    assert archive.run(second).messages_added == 0


def test_other_platforms_stay_as_they_are(exports):
    archive, _ = exports
    archive.change(
        "INSERT INTO conversations (id, platform, platform_id) VALUES ('c', 'imessage', 'x_1234567890')"
    )
    archive.change(
        """INSERT INTO messages (id, platform, conversation_id, timestamp, message_type, text)
                      VALUES ('imessage:1', 'imessage', 'c', '2022-05-01T10:00:00+00:00', 'text', 'Hello there')"""
    )
    row = "SELECT * FROM messages WHERE platform = 'imessage'"
    before = tuple(archive.query(row)[0])
    repair(archive.path, apply=True)
    assert tuple(archive.query(row)[0]) == before


def test_command(exports, capsys):
    archive, _ = exports
    folder = ["--data", str(archive.path.parent)]
    assert main(folder) == 0
    preview = capsys.readouterr().out
    assert "This would change" in preview and "Nothing changed yet" in preview
    assert main([*folder, "--apply"]) == 0
    assert "messages.db.backup-" in capsys.readouterr().out
    assert main(folder) == 0
    assert capsys.readouterr().out == "Nothing to repair.\n"
    # Messages and names are private
    for private in ("Hello", "Alex", "alex", "Cleo"):
        assert private not in preview


def test_command_without_database(tmp_path, capsys):
    assert main(["--data", str(tmp_path)]) == 1
    assert "no viewer data" in capsys.readouterr().err
