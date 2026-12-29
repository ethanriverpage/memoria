"""Tests for standalone/export_imessage_mac.py, on a copy of the sample Mac export."""

import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import date

import pytest

from common.files.types import ALL_EXTENSIONS
from processors.imessage.preprocess import IMessagePreprocessor
from processors.imessage.processor import IMessageProcessor
from standalone import export_imessage_mac as exporter
from tests.helpers.sample_exports import SAMPLES

SAMPLE = SAMPLES / "imessage-mac-20251202"


def execute(messages, sql, *args):
    with closing(sqlite3.connect(messages / "chat.db")) as conn, conn:
        return conn.execute(sql, args).fetchall()


def media_file(messages, suffix):
    """A downloaded attachment of a type, as (database path, path on disk)."""
    rows = execute(
        messages,
        "SELECT filename FROM attachment WHERE transfer_state = 5 "
        "AND lower(filename) LIKE ? ORDER BY ROWID",
        f"%{suffix}",
    )
    for (name,) in rows:
        path = messages / name.replace(exporter.DB_PREFIX, "")
        if path.is_file():
            return name, path
    raise AssertionError(f"No {suffix} in the sample")


@pytest.fixture
def messages(tmp_path):
    """A Messages folder with every attachment downloaded."""
    folder = tmp_path / "Messages"
    shutil.copytree(SAMPLE, folder)
    (folder / "contacts.vcf").unlink()
    rows = execute(folder, "SELECT ROWID, filename FROM attachment")
    for rowid, name in rows:
        path = exporter.relative_path(name)
        if path is None or not (folder / path).is_file():
            execute(
                folder,
                "DELETE FROM message_attachment_join WHERE attachment_id = ?",
                rowid,
            )
    execute(folder, "UPDATE attachment SET transfer_state = 5")
    return folder


@pytest.fixture
def run(messages, tmp_path):
    def run_export(*args):
        dest = tmp_path / "exports"
        return exporter.main(["--source", str(messages), "--dest", str(dest), *args])

    return run_export


@pytest.fixture
def export(tmp_path):
    return tmp_path / "exports" / f"imessage-mac-{date.today():%Y%m%d}"


def assert_nothing_exported(tmp_path):
    dest = tmp_path / "exports"
    assert not dest.exists() or list(dest.iterdir()) == []


def test_export_is_complete_and_works_with_memoria(run, messages, export):
    before = exporter.file_sizes(messages)
    assert run() == 0

    assert exporter.file_sizes(export / "Attachments") == exporter.file_sizes(
        messages / "Attachments"
    )
    assert sorted(p.name for p in export.iterdir()) == ["Attachments", "chat.db"]
    assert exporter.file_sizes(messages) == before
    assert IMessageProcessor.detect(export)
    assert [p.name for p in export.parent.iterdir()] == [export.name]


def test_device_name_is_the_one_memoria_reads(run, export, tmp_path):
    assert run("--device", "my_mac") == 0
    folder = export.with_name(export.name.replace("mac", "my_mac"))
    preprocessor = IMessagePreprocessor([folder], tmp_path / "out")
    assert preprocessor.detect_username().username == "my_mac"


@pytest.mark.parametrize("name", ["m3-mbp", "my mac", "../mac", ""])
def test_device_name_that_memoria_cannot_read(run, name, tmp_path):
    with pytest.raises(SystemExit):
        run("--device", name)
    assert_nothing_exported(tmp_path)


def test_stops_if_an_attachment_is_not_downloaded(run, messages, tmp_path, capsys):
    name, path = media_file(messages, ".jpg")
    path.unlink()
    execute(
        messages, "UPDATE attachment SET transfer_state = 0 WHERE filename = ?", name
    )

    assert run() == 1
    output = capsys.readouterr()
    assert "1  not downloaded" in output.out
    assert "All Downloaded" in output.err
    assert path.name not in output.out + output.err
    assert_nothing_exported(tmp_path)


def test_counts_a_download_that_has_no_path_yet(run, messages, tmp_path, capsys):
    name, _ = media_file(messages, ".jpg")
    execute(
        messages,
        "UPDATE attachment SET transfer_state = 0, filename = NULL, "
        "transfer_name = 'IMG_1.JPG' WHERE filename = ?",
        name,
    )
    assert run() == 1
    assert "1  not downloaded" in capsys.readouterr().out
    assert_nothing_exported(tmp_path)


def test_stops_if_a_downloaded_file_is_gone(run, messages, tmp_path, capsys):
    media_file(messages, ".jpg")[1].unlink()
    assert run() == 1
    assert "1  marked as downloaded, but not on this Mac" in capsys.readouterr().out
    assert_nothing_exported(tmp_path)


def test_allow_missing(run, messages, export):
    media_file(messages, ".jpg")[1].unlink()
    assert run("--allow-missing") == 0
    assert IMessageProcessor.detect(export)


def test_other_missing_files_do_not_matter(run, messages):
    """Memoria doesn't process documents, so they shouldn't stop an export."""
    name, path = media_file(messages, ".jpg")
    path.unlink()
    execute(
        messages,
        "UPDATE attachment SET filename = ? WHERE filename = ?",
        name + ".pdf",
        name,
    )
    assert run() == 0


def test_reports_placeholders_and_unmarked_files(run, messages, capsys):
    media_file(messages, ".mov")[1].write_bytes(b"\x00" * 100)
    name, _ = media_file(messages, ".jpg")
    execute(
        messages, "UPDATE attachment SET transfer_state = 0 WHERE filename = ?", name
    )
    assert run() == 0
    output = capsys.readouterr().out
    assert "1  videos that may be iCloud placeholders" in output
    assert "1  on this Mac, but not marked as downloaded" in output


def test_database_copy_has_changes_from_the_wal_file(run, messages, export):
    """Messages keeps new messages in chat.db-wal while it's open."""
    with closing(sqlite3.connect(messages / "chat.db")) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        with conn:
            conn.execute("UPDATE message SET text = 'only in the WAL file'")
        assert (messages / "chat.db-wal").stat().st_size > 0
        assert run() == 0

    assert not (export / "chat.db-wal").exists()
    assert execute(export, "SELECT DISTINCT text FROM message") == [
        ("only in the WAL file",)
    ]


def test_copies_other_folders_with_attachments(run, messages, export):
    name, path = media_file(messages, ".jpg")
    other = messages / "StickerCache" / path.name
    other.parent.mkdir()
    path.rename(other)
    execute(
        messages,
        "UPDATE attachment SET filename = ? WHERE filename = ?",
        f"{exporter.DB_PREFIX}StickerCache/{path.name}",
        name,
    )
    (messages / "Unrelated").mkdir()
    assert run() == 0
    assert (export / "StickerCache" / path.name).is_file()
    assert not (export / "Unrelated").exists()


def test_does_not_replace_an_export(run, export, capsys):
    export.mkdir(parents=True)
    (export / "keep").touch()
    assert run() == 1
    assert "already exists" in capsys.readouterr().err
    assert [p.name for p in export.iterdir()] == ["keep"]


def test_destination_in_the_messages_folder(messages, capsys):
    before = exporter.file_sizes(messages)
    dest = messages / "Attachments" / "exports"
    assert exporter.main(["--source", str(messages), "--dest", str(dest)]) == 1
    assert "outside the Messages folder" in capsys.readouterr().err
    assert exporter.file_sizes(messages) == before


def test_without_full_disk_access(run, monkeypatch, tmp_path, capsys):
    def denied(path):
        raise PermissionError(1, "Operation not permitted", str(path))

    monkeypatch.setattr(exporter.os, "listdir", denied)
    assert run() == 1
    assert "Full Disk Access" in capsys.readouterr().err
    assert_nothing_exported(tmp_path)


@pytest.mark.parametrize("name", ["chat.db", "Attachments"])
def test_folder_without_messages_data(run, messages, name, tmp_path, capsys):
    (messages / name).rename(messages / "renamed")
    assert run() == 1
    assert f"has no {name}" in capsys.readouterr().err
    assert_nothing_exported(tmp_path)


def test_damaged_database(run, messages, tmp_path, capsys):
    (messages / "chat.db").write_bytes(b"not a database" * 100)
    assert run() == 1
    assert "Couldn't copy the database" in capsys.readouterr().err
    assert_nothing_exported(tmp_path)


def test_incomplete_copy_is_removed(run, monkeypatch, tmp_path, capsys):
    real = exporter.file_sizes

    def one_file_short(folder):
        sizes = real(folder)
        if ".imessage-export-" in str(folder):
            sizes.popitem()
        return sizes

    monkeypatch.setattr(exporter, "file_sizes", one_file_short)
    assert run() == 1
    assert "missing or different" in capsys.readouterr().err
    assert_nothing_exported(tmp_path)


@pytest.mark.skipif(sys.platform != "darwin", reason="uses the cp of macOS")
def test_copy_error_does_not_show_file_names(run, messages, tmp_path, capsys):
    _, path = media_file(messages, ".jpg")
    path.chmod(0)
    try:
        assert run() == 1
    finally:
        path.chmod(0o644)
    error = capsys.readouterr().err
    assert "Permission denied" in error
    assert path.name not in error
    assert_nothing_exported(tmp_path)


def test_contacts_reminder(run, export, capsys):
    assert run("--device", "first") == 0
    assert "vCard" in capsys.readouterr().out

    (export.parent / "contacts.vcf").touch()
    assert run("--device", "second") == 0
    assert "vCard" not in capsys.readouterr().out


def test_media_extensions_match_memoria():
    assert exporter.MEDIA_EXTENSIONS == ALL_EXTENSIONS
