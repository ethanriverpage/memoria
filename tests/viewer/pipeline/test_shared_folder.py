"""Contacts in exports, and exports that are imported again from another folder."""

import shutil

import pytest

import viewer.db.connection as connection
from tests.helpers.export_state import snapshot
from tests.helpers.sample_exports import SAMPLES
from viewer import update_paths
from viewer.db import close_pool, get_connection, init_database
from viewer.db.enums import ImportStatus, Platform
from viewer.locks import SITE_LOCK, file_lock
from viewer.pipeline.coordinator import ImportCoordinator
from viewer.processors.google_chat import GoogleChatProcessor
from viewer.processors.imessage import IMessageProcessor
from viewer.processors.registry import ProcessorRegistry

MAC = "imessage-mac-20251202"
IPHONE = "imessage-iph13p-20251101"
GOOGLE = "google-alexrivera-20251007"
CARDS = 7  # In the samples
CARD = "BEGIN:VCARD\nFN:{name}\nTEL:{phone}\nEND:VCARD\n"


@pytest.fixture
def data(tmp_path, monkeypatch):
    close_pool()
    monkeypatch.setattr(connection, "_DATABASE_PATH", None)
    folder = tmp_path / "data"
    folder.mkdir()
    init_database(folder / "messages.db")
    return folder


def add(folder, sample=MAC):
    shutil.copytree(SAMPLES / sample, folder)
    return folder


def run_import(root, **options):
    coordinator = ImportCoordinator(root)
    coordinator.registry = ProcessorRegistry()
    coordinator.registry.register(Platform.IMESSAGE, IMessageProcessor())
    coordinator.registry.register(Platform.GOOGLE_CHAT, GoogleChatProcessor())
    log = coordinator.run(**options)
    assert log.status == ImportStatus.COMPLETED and not log.messages_failed
    return log


def rows(query):
    with get_connection() as conn:
        return [tuple(row) for row in conn.execute(query)]


def names():
    query = "SELECT display_name FROM contacts WHERE NOT is_me ORDER BY display_name"
    return [name for (name,) in rows(query)]


def count(table):
    return rows(f"SELECT COUNT(*) FROM {table}")[0][0]


class TestContacts:
    def test_contacts_of_an_export(self, data, tmp_path):
        export = add(tmp_path / "exports/imessage-mac")
        log = run_import(tmp_path / "exports", export_paths=[str(export)])
        assert log.contacts_created == CARDS
        # They came before the messages, so their senders have the names right away
        assert rows(
            "SELECT 1 FROM messages m"
            " JOIN contact_identities i ON i.id = m.sender_identity_id"
            " JOIN contacts c ON c.id = i.contact_id"
            " WHERE c.display_name_source = 'vcard' AND NOT c.is_me LIMIT 1"
        )

    def test_importing_twice_adds_nothing(self, data, tmp_path):
        add(tmp_path / "exports/imessage-mac")
        run_import(tmp_path / "exports")
        before = {t: count(t) for t in ("contacts", "contact_identities")}
        assert run_import(tmp_path / "exports").contacts_created == 0
        assert {t: count(t) for t in before} == before

    def test_same_file_in_two_exports_and_next_to_them(self, data, tmp_path):
        root = tmp_path / "exports"
        first = add(root / "imessage-1")
        add(root / "imessage-2")
        shutil.copy(first / "contacts.vcf", root / "contacts.vcf")
        assert run_import(root).contacts_created == CARDS

    def test_only_from_the_chosen_exports(self, data, tmp_path):
        root = tmp_path / "exports"
        chosen, other = add(root / "imessage-1"), add(root / "imessage-2")
        (chosen / "contacts.vcf").write_text(
            CARD.format(name="One", phone="+14045550001")
        )
        (other / "contacts.vcf").write_text(
            CARD.format(name="Two", phone="+14045550002")
        )
        (root / "contacts.vcf").write_text(
            CARD.format(name="Three", phone="+14045550003")
        )
        run_import(root, export_paths=[str(chosen)])
        assert "One" in names() and not {"Two", "Three"} & set(names())

    def test_the_last_name_wins_every_time(self, data, tmp_path):
        root = tmp_path / "exports"
        for number in (3, 1, 2):
            export = add(root / f"imessage-{number}")
            card = CARD.format(name=f"Name {number}", phone="+14045550001")
            (export / "contacts.vcf").write_text(card)
        (root / "contacts.vcf").write_text(
            CARD.format(name="Root", phone="+14045550001")
        )
        for _ in range(2):
            run_import(root)
            assert [
                n for n in names() if n in ("Root", "Name 1", "Name 2", "Name 3")
            ] == ["Name 3"]


class TestImportLeavesExportsAlone:
    def test_nothing_is_written(self, data, tmp_path):
        root = tmp_path / "exports"
        add(root / "imessage-mac")
        add(root / "google/Takeout", GOOGLE)
        before = snapshot(root)
        assert run_import(root).messages_added
        assert snapshot(root) == before


class TestMissingAttachments:
    def test_found_by_the_next_import(self, data, tmp_path):
        add(tmp_path / "exports/imessage-mac")
        run_import(tmp_path / "exports")
        query = "SELECT source_path, size_bytes, checksum, is_missing FROM attachments"
        before = sorted(rows(query), key=str)
        id, path = rows(
            "SELECT id, source_path FROM attachments WHERE NOT is_missing LIMIT 1"
        )[0]
        folder, name = path.rsplit("/", 1)
        with get_connection() as conn:
            # As when only the exact name was looked for
            conn.execute(
                "UPDATE attachments SET source_path = ?, size_bytes = NULL,"
                " checksum = NULL, is_missing = TRUE WHERE id = ?",
                (f"{folder}/{name.swapcase()}", id),
            )
            conn.commit()
        assert run_import(tmp_path / "exports").messages_added == 0
        assert sorted(rows(query), key=str) == before


def state():
    """Everything that must not get duplicates."""
    return {
        t: count(t) for t in ("messages", "attachments", "exports", "conversations")
    }


class TestMovedExports:
    @pytest.fixture
    def old(self, data, tmp_path):
        root = tmp_path / "import"
        add(root / "imessage/imessage-mac")
        add(root / "google_chat/Takeout", GOOGLE)
        run_import(root)
        return root

    def move(self, old, tmp_path, copy=False):
        new = tmp_path / "exports"
        new.mkdir()
        (new / "google-alexrivera").mkdir()
        change = shutil.copytree if copy else shutil.move
        change(old / "imessage/imessage-mac", new / "imessage-mac")
        change(old / "google_chat/Takeout", new / "google-alexrivera/Takeout")
        return [
            (old / "imessage/imessage-mac", new / "imessage-mac"),
            (old / "google_chat/Takeout", new / "google-alexrivera/Takeout"),
        ]

    @pytest.mark.parametrize("copy", [False, True])
    def test_import_again_after_the_command(self, old, data, tmp_path, copy):
        before = state()
        for source, target in self.move(old, tmp_path, copy):
            command = [str(source), str(target), "--data", str(data), "--apply"]
            assert update_paths.main(command) == 0
        log = run_import(tmp_path / "exports")
        assert log.messages_added == 0 and state() == before
        paths = rows("SELECT source_path FROM attachments WHERE NOT is_missing")
        assert paths and all(str(tmp_path / "exports") in path for (path,) in paths)
        assert sorted(rows("SELECT path, full_path FROM exports")) == [
            (name, str(tmp_path / "exports" / name))
            for name in ("google-alexrivera", "imessage-mac")
        ]

    @pytest.mark.parametrize("copy", [False, True])
    def test_import_again_before_the_command(self, old, data, tmp_path, copy):
        (source, target), _ = self.move(old, tmp_path, copy)
        shutil.rmtree(tmp_path / "exports/google-alexrivera")
        before = state()
        assert run_import(tmp_path / "exports").messages_added == 0
        assert state() == before
        command = [str(source), str(target), "--data", str(data), "--apply"]
        assert update_paths.main(command) == 0
        found = rows(
            "SELECT source_path FROM attachments WHERE NOT is_missing"
            " AND source_path LIKE '%/Attachments/%'"
        )
        assert found and all(path.startswith(str(target)) for (path,) in found)

    def test_other_export_with_the_same_name(self, data, tmp_path):
        """Only the same files make it the same export."""
        add(tmp_path / "import/a/backup")
        add(tmp_path / "import/b/backup", IPHONE)
        run_import(tmp_path / "import")
        assert count("exports") == 2


class TestUpdatePaths:
    @pytest.fixture
    def moved(self, data, tmp_path):
        """Three attachments: one moved, one lost, and one that is another file now."""
        old, new = tmp_path / "old_%", tmp_path / "new"
        new.mkdir()
        (new / "same.jpg").write_bytes(b"1234")
        (new / "other.jpg").write_bytes(b"12345678")
        with connection.get_transaction() as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            attachments = [
                ("same", old / "same.jpg", 4),
                ("lost", old / "lost.jpg", 4),
                ("other", old / "other.jpg", 4),
                ("unknown", old / "same.jpg", None),
                ("neighbor", f"{old}er/same.jpg", 4),
                ("elsewhere", tmp_path / "old-x/same.jpg", 4),
            ]
            for id, path, size in attachments:
                conn.execute(
                    "INSERT INTO attachments (id, message_id, source_path, size_bytes)"
                    " VALUES (?, 'm', ?, ?)",
                    (id, str(path), size),
                )
            for id, path in (("e1", old), ("e2", old / "gone")):
                conn.execute(
                    "INSERT INTO exports (id, path, full_path, platform)"
                    " VALUES (?, ?, ?, 'imessage')",
                    (id, id, str(path)),
                )
        return old, new

    def run(self, data, old, new, *options):
        return update_paths.main([str(old), str(new), "--data", str(data), *options])

    def paths(self):
        return dict(rows("SELECT id, source_path FROM attachments"))

    def test_dry_run_is_the_default(self, moved, data, capsys):
        before = self.paths()
        assert self.run(data, *moved) == 0
        out = capsys.readouterr().out
        assert "Would change: 1" in out and "Nothing was changed yet" in out
        assert self.paths() == before

    def test_apply(self, moved, data, capsys):
        old, new = moved
        before = self.paths()
        files = snapshot(new)
        assert self.run(data, old, new, "--apply") == 0
        out = capsys.readouterr().out
        assert "Changed: 1" in out
        assert "nothing at the new path: 1" in out
        assert "another size at the new path: 2" in out
        assert self.paths() == {**before, "same": str(new / "same.jpg")}
        assert rows("SELECT full_path FROM exports ORDER BY id") == [
            (str(new),),
            (str(old / "gone"),),
        ]
        assert snapshot(new) == files

    def test_refuses_while_the_site_runs(self, moved, data, capsys):
        before = self.paths()
        with file_lock(data / SITE_LOCK, shared=True):
            assert self.run(data, *moved, "--apply") == 1
            assert "Stop it first" in capsys.readouterr().err
            assert self.paths() == before
            # Looking is always fine
            assert self.run(data, *moved) == 0

    def test_the_site_holds_the_lock(self, moved, data, monkeypatch):
        from fastapi.testclient import TestClient
        from viewer.api.server import app

        monkeypatch.setenv("DATABASE_PATH", str(data / "messages.db"))
        with TestClient(app):
            assert self.run(data, *moved, "--apply") == 1
        assert self.run(data, *moved, "--apply") == 0

    def test_all_or_nothing(self, moved, data, monkeypatch):
        with connection.get_transaction() as conn:
            conn.execute(
                "CREATE TRIGGER refuse BEFORE UPDATE ON exports"
                " BEGIN SELECT RAISE(ABORT, 'no'); END"
            )
        before = self.paths()
        assert self.run(data, *moved, "--apply") == 1
        assert self.paths() == before

    def test_wrong_folders(self, data, tmp_path, capsys):
        assert self.run(data, tmp_path / "old", tmp_path / "none") == 1
        assert self.run(tmp_path / "nothing", tmp_path, tmp_path) == 1
