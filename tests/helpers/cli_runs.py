"""Run the memoria command line in tests, with a fake Immich command."""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
KEY = "FAKE-SECRET-KEY"


def run(tmp_path: Path, *args: str, upload: bool = False, **env_extra: str):
    """Run the command line and return (exit code, events, raw events, output)."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("IMMICH", "MEMORIA", "DEDUP", "CROSS_", "CONSOLIDATE"))
    }
    env["PREPROCESSING_DIR"] = str(tmp_path / "pre")
    if upload:
        fake = tmp_path / "bin/immich"
        fake.parent.mkdir(exist_ok=True)
        # Uploads to an iMessage album fail
        fake.write_text('#!/bin/sh\ncase "$*" in *iMessage/*) exit 3;; esac\n')
        fake.chmod(0o755)
        env["PATH"] = f"{fake.parent}:{env['PATH']}"
        env["IMMICH_INSTANCE_URL"] = "http://127.0.0.1:9"
        env["IMMICH_API_KEY"] = KEY
        env["IMMICH_TAG_PLATFORMS"] = "false"
    else:
        args += ("--skip-upload",)
    env.update(env_extra)
    path = tmp_path / "events.jsonl"
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "memoria.py"), *args]
        + ["-o", str(tmp_path / "out"), "--events-file", str(path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        stdin=subprocess.DEVNULL,
    )
    raw = path.read_text() if path.exists() else ""
    events = [json.loads(line) for line in raw.splitlines()]
    return result.returncode, events, raw, result.stdout + result.stderr
