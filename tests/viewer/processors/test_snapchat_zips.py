"""Tests for importing Snapchat's zips the way they are downloaded."""

import pytest

from tests.helpers.snapchat_zips import make_export
from viewer.db.enums import Platform
from viewer.processors import snapchat
from viewer.processors.registry import ProcessorRegistry
from viewer.processors.snapchat import SnapchatProcessor
from viewer.processors.types import NormalizedMessage


@pytest.fixture
def export(tmp_path, monkeypatch):
    monkeypatch.setattr(snapchat, "get_db_path", lambda: tmp_path / "data/messages.db")
    return make_export(tmp_path / "import/snapchat/snapchat-alexrivera-20231201")


def attachments(export):
    records = SnapchatProcessor().extract(export)
    messages = [r for r in records if isinstance(r, NormalizedMessage)]
    assert len(messages) == 2
    return [a.source_path for m in messages for a in m.attachments]


def test_found_without_unpacking(export, tmp_path):
    registry = ProcessorRegistry()
    registry.register(Platform.SNAPCHAT, SnapchatProcessor())
    (found,) = registry.scan_import_directory(tmp_path / "import")
    assert (found.path, found.estimated_messages) == (export, 2)
    assert found.me_identity.identifier == "alexrivera"
    assert not (tmp_path / "data").exists()


def test_files_stay_after_the_import(export, tmp_path):
    before = sorted(p.name for p in export.iterdir())
    (path,) = attachments(export)
    assert path.is_file() and tmp_path / "data" in path.parents
    assert sorted(p.name for p in export.iterdir()) == before
    assert attachments(export) == [path]  # Not unpacked again


def test_changed_zips_are_unpacked_next_to_the_old_ones(export):
    (old,) = attachments(export)
    (export / "mydata~1.zip").rename(export / "mydata~3.zip")
    (new,) = attachments(export)
    assert old != new and old.is_file() and new.is_file()


def test_memories_alone_are_no_messages(tmp_path):
    export = make_export(tmp_path / "snapchat-alexrivera-20231201", messages=False)
    assert SnapchatProcessor().detect(export) == (False, 0.0)
