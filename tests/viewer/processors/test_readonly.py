"""Exports are never written to, not even by SQLite."""

import os
import shutil
import sqlite3
import tempfile

import pytest

from tests.helpers.export_state import snapshot
from tests.helpers.sample_exports import copy_sample_exports
from viewer.processors.imessage import IMessageProcessor
from viewer.processors.readonly import open_readonly
from viewer.processors.types import NormalizedMessage

SAMPLE = "imessage-mac-20251202"
MESSAGES = 400


@pytest.fixture
def export(tmp_path):
    return copy_sample_exports(tmp_path / "exports", [SAMPLE]) / SAMPLE


@pytest.fixture
def temporary(tmp_path, monkeypatch):
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def use_wal(export, text=None):
    """Put the database into WAL mode, with a change that is only in the -wal file."""
    database = export / "chat.db"
    writer = sqlite3.connect(database)
    writer.execute("PRAGMA journal_mode = WAL")
    if text is None:
        writer.close()
        assert not (export / "chat.db-wal").exists()
        return
    writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    writer.execute("UPDATE message SET text = ? WHERE ROWID < 50", (text,))
    writer.commit()
    # Closing would move the change into the database, so take copies before that
    wal = export / "copy"
    shutil.copy(export / "chat.db-wal", wal)
    main = export / "main"
    shutil.copy(database, main)
    writer.close()
    os.replace(main, database)
    os.replace(wal, export / "chat.db-wal")
    (export / "chat.db-shm").unlink(missing_ok=True)


def read_everything(export):
    """Do what a scan and an import do. Returns the texts."""
    processor = IMessageProcessor()
    assert processor.detect(export) == (True, 1.0)
    assert processor.estimate_count(export) == MESSAGES
    processor.get_me_identity(export)
    records = list(processor.extract(export))
    return [r.text for r in records if isinstance(r, NormalizedMessage)]


@pytest.mark.parametrize("pending", [None, "only in the wal"])
def test_database_in_wal_mode(export, temporary, pending):
    use_wal(export, pending)
    before = snapshot(export)
    texts = read_everything(export)
    assert snapshot(export) == before
    assert (pending in texts) == (pending is not None)
    assert not list(temporary.iterdir())


@pytest.mark.parametrize("pending", [None, "only in the wal"])
@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="Needs file permissions"
)
def test_read_only_export(export, temporary, pending):
    use_wal(export, pending)
    paths = [export, *export.rglob("*")]
    for path in paths:
        path.chmod(0o500 if path.is_dir() else 0o400)
    try:
        assert read_everything(export)
    finally:
        for path in paths:
            path.chmod(0o700)
    assert not list(temporary.iterdir())


def test_empty_wal_file_needs_no_copy(export, monkeypatch):
    use_wal(export)
    (export / "chat.db-wal").touch()
    monkeypatch.setattr(shutil, "copyfile", None)
    before = snapshot(export)
    assert read_everything(export)
    assert snapshot(export) == before


def test_copy_is_deleted_after_errors(export, temporary):
    use_wal(export, "pending")
    with pytest.raises(ZeroDivisionError):
        with open_readonly(export / "chat.db"):
            (folder,) = temporary.iterdir()
            assert folder.stat().st_mode & 0o077 == 0
            1 / 0
    assert not list(temporary.iterdir())


def test_copy_is_deleted_if_an_import_stops_early(export, temporary):
    use_wal(export, "pending")
    records = IMessageProcessor().extract(export)
    next(records)
    assert list(temporary.iterdir())
    records.close()
    assert not list(temporary.iterdir())


def test_scans_look_into_a_database_once(export, monkeypatch):
    from viewer.processors import imessage

    opened = []

    def count(path):
        opened.append(path)
        return open_readonly(path)

    monkeypatch.setattr(imessage, "open_readonly", count)
    processor = IMessageProcessor()
    for _ in range(2):
        processor.detect(export)
        processor.estimate_count(export)
        processor.get_me_identity(export)
    assert len(opened) == 1

    with sqlite3.connect(export / "chat.db") as db:
        db.execute("DELETE FROM message")
    db.close()
    assert processor.estimate_count(export) == 0
