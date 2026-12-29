"""What must not get into logs, as the web interface shows them."""

import logging
import subprocess
from pathlib import Path

import pytest

from common.media import overlay
from common.runs import runner
from common.runs.options import RunOptions


def test_failed_overlay_command_has_no_caption(tmp_path, monkeypatch, caplog):
    def fail(command, **_):
        assert any("SECRET" in part for part in command)
        return subprocess.CompletedProcess(command, 1, "", "broken")

    monkeypatch.setattr(overlay.subprocess, "run", fail)
    names = ("with.mkv", "main.mkv", "out.mkv")
    paths = [tmp_path / name for name in names]
    for path in paths[:2]:
        path.write_bytes(b"x")
    with caplog.at_level(logging.DEBUG):
        assert not overlay._pass3_combine_and_embed(*paths, description="SECRET&#xa;SECRET")
    assert "-metadata comment -metadata description" in caplog.text
    assert "SECRET" not in caplog.text


def test_unexpected_error_says_where_but_not_what(monkeypatch, caplog):
    def fail(*_):
        raise ValueError("SECRET")

    monkeypatch.setattr(runner, "_run", fail)
    monkeypatch.setattr(runner, "_find_exports", lambda _: ([Path("a")], None))
    with pytest.raises(ValueError):
        runner.execute_run(RunOptions(input_dir="a"), registry=object())
    assert "unexpected ValueError in test_log_privacy.py:" in caplog.text
    assert "from runner.py:" in caplog.text
    assert "SECRET" not in "".join(r.getMessage() for r in caplog.records)
