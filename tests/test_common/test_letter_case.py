"""Files whose name differs in letter case from the recorded one."""

import os
from unittest.mock import patch

from common.files.letter_case import find_file


def test_name_on_disk_is_returned(tmp_path):
    (tmp_path / "IMG_1.MOV").write_bytes(b"video")
    # Also where the file system ignores letter case, so that paths can be compared
    assert str(find_file(tmp_path / "IMG_1.mov")) == str(tmp_path / "IMG_1.MOV")
    assert str(find_file(tmp_path / "IMG_1.MOV")) == str(tmp_path / "IMG_1.MOV")


def test_other_names_and_folders_do_not_count(tmp_path):
    (tmp_path / "IMG_1.MOV").write_bytes(b"video")
    assert find_file(tmp_path / "IMG_2.mov") is None
    assert find_file(tmp_path / "IMG_1.mp4") is None
    assert find_file(tmp_path / "missing/IMG_1.MOV") is None


def test_never_a_guess_between_two_files(tmp_path):
    (tmp_path / "img_1.mov").write_bytes(b"a")
    with patch.object(os, "listdir", return_value=["img_1.mov", "IMG_1.MOV"]):
        assert find_file(tmp_path / "Img_1.mov") is None
        assert find_file(tmp_path / "img_1.mov") == tmp_path / "img_1.mov"
