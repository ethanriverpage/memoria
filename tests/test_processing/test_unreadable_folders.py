"""Files in folders that can't be listed must not go missing without a word."""

import os
from pathlib import Path

import pytest

from common.files.scanner import (
    collect_media_files,
    find_unreadable_folders,
    iter_files,
    iter_media_files,
    iter_subdirs,
    list_matching,
)
from processors.google_photos.preprocess import GooglePhotosPreprocessor
from processors.imessage.preprocess import IMessagePreprocessor
from tests.fixtures.generators import (
    create_google_chat_export,
    create_google_photos_export,
)
from tests.fixtures.media_samples import write_media_file
from tests.helpers.cli_runs import run


@pytest.fixture
def close():
    """Return a function that takes away the permission to read a folder."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root can read every folder")
    closed = []

    def _close(folder: Path) -> Path:
        folder.chmod(0)
        closed.append(folder)
        return folder

    yield _close
    for folder in closed:
        folder.chmod(0o700)


@pytest.fixture
def folder(tmp_path):
    """A folder with a photo, and another photo in a folder inside."""
    write_media_file(tmp_path / "export/a.jpg")
    write_media_file(tmp_path / "export/more/b.jpg")
    return tmp_path / "export"


class TestScanner:
    @pytest.mark.parametrize(
        "scan", [iter_media_files, lambda p: collect_media_files([p])]
    )
    def test_folder_inside(self, folder, close, scan):
        closed = close(folder / "more")
        with pytest.raises(PermissionError) as error:
            list(scan(folder))
        assert error.value.filename == str(closed)

    @pytest.mark.parametrize(
        "scan",
        [
            iter_files,
            iter_subdirs,
            iter_media_files,
            lambda p: iter_media_files(p, recursive=False),
            lambda p: list_matching(p, "*"),
        ],
    )
    def test_folder_itself(self, folder, close, scan):
        close(folder)
        with pytest.raises(PermissionError):
            list(scan(folder))

    @pytest.mark.parametrize(
        "scan",
        [iter_files, iter_subdirs, iter_media_files, lambda p: list_matching(p, "*")],
    )
    def test_missing_folder_is_empty(self, tmp_path, scan):
        assert list(scan(tmp_path / "missing")) == []

    def test_folder_that_disappears(self, folder, monkeypatch):
        """Such as when the connection to a network share is lost."""
        fail_to_list(monkeypatch, folder / "more", FileNotFoundError)
        with pytest.raises(FileNotFoundError):
            list(iter_media_files(folder))

    def test_skipped_folders_do_not_matter(self, folder, close):
        for name in (".Trashes", "@eaDir"):
            (folder / name).mkdir()
            close(folder / name)
        assert len(list(iter_media_files(folder))) == 2
        assert find_unreadable_folders(folder) == []

    def test_all_unreadable_folders_are_found(self, folder, close):
        (folder / "other").mkdir()
        closed = {str(close(folder / name)) for name in ("more", "other")}
        assert {e.filename for e in find_unreadable_folders(folder)} == closed

    def test_list_matching(self, folder):
        assert list_matching(folder, "*.jpg") == [folder / "a.jpg"]


def fail_to_list(monkeypatch, folder: Path, error: type) -> None:
    """Let listing one folder fail."""
    scandir = os.scandir

    def _scandir(path="."):
        if Path(path) == folder:
            raise error(5, "Input/output error", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", _scandir)


def test_album_that_fails_after_the_check(tmp_path, monkeypatch):
    export = create_google_photos_export(tmp_path / "google-me-20250101")
    preprocessor = GooglePhotosPreprocessor(export, tmp_path / "out")
    album = preprocessor.scan_albums()[0][1]
    fail_to_list(monkeypatch, album, OSError)
    monkeypatch.setattr(preprocessor, "scan_albums", lambda: [(album.name, album)])
    with pytest.raises(OSError):
        preprocessor.process_albums()


def test_every_combined_imessage_export_is_checked(tmp_path):
    paths = [tmp_path / "one", tmp_path / "two"]
    assert IMessagePreprocessor(paths, tmp_path / "out").source_paths() == paths


@pytest.mark.parametrize(
    "closed", ["Google Photos/Trip", "Google Photos", "Google Chat/Groups/DM x"]
)
def test_run_fails_and_names_the_folder(tmp_path, close, closed):
    """Also if the platform isn't recognized without the folder."""
    export = tmp_path / "google-me-20250101"
    create_google_photos_export(export)
    create_google_chat_export(export)
    root = export / "Takeout" if (export / "Takeout").is_dir() else export
    (root / closed).mkdir(parents=True, exist_ok=True)
    close(root / closed)

    code, events, _, output = run(tmp_path, str(export))

    assert code != 0
    assert "failed" in {e.get("status") for e in events}
    text = "".join(output.split())  # Long lines are wrapped
    assert "".join(closed.split()) in text
    assert "Permissiondenied" in text
