"""Processing reads the database of an iMessage export without writing to the export."""

import os
import tempfile

import pytest

from processors.imessage.preprocess import IMessagePreprocessor
from tests.helpers.export_state import snapshot
from tests.helpers.processing import run_preprocessor
from tests.helpers.sample_exports import copy_sample_exports
from tests.helpers.wal import read_only, use_wal

SAMPLE = "imessage-mac-20251202"


@pytest.fixture
def export(tmp_path):
    return copy_sample_exports(tmp_path / "exports", [SAMPLE]) / SAMPLE


@pytest.fixture
def temporary(tmp_path, monkeypatch):
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def check_processing(export, output, pending):
    result = run_preprocessor(IMessagePreprocessor, export, output)
    assert result.success
    assert result.count_output_media()
    # Changes that are only in the -wal file must not be ignored
    text = (output / "metadata.json").read_text(encoding="utf-8")
    assert pending is None or pending in text


@pytest.mark.parametrize("pending", [None, "only in the wal"])
def test_database_in_wal_mode(export, temporary, tmp_path, pending):
    use_wal(export, pending)
    before = snapshot(export)
    check_processing(export, tmp_path / "output", pending)
    assert snapshot(export) == before
    assert not list(temporary.iterdir())


@pytest.mark.parametrize("pending", [None, "only in the wal"])
@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="Needs file permissions"
)
def test_read_only_export(export, temporary, tmp_path, pending):
    use_wal(export, pending)
    with read_only(export):
        check_processing(export, tmp_path / "output", pending)
    assert not list(temporary.iterdir())
