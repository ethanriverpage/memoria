"""Convert videos that browsers can't play, and keep the result for the next time.

Snapchat videos with an overlay are Matroska files, with the original as a second video.
"""

import hashlib
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Dict, List

from viewer.db import get_db_path
from viewer.private import make_private_file, make_private_folder

logger = logging.getLogger(__name__)

UNPLAYABLE = {".mkv"}

_TIMEOUT = 600
_MAX_BYTES = 5 * 1024**3
_lock = threading.Lock()
_running: Dict[str, threading.Lock] = {}
_slots = threading.Semaphore(2)  # Each conversion uses several processors


class ConversionError(Exception):
    """A video can't be converted."""


def playable_folder() -> Path:
    """Return the folder with the converted videos. They can be deleted at any time."""
    return get_db_path().parent / "playable"


def delete_playable() -> None:
    """Delete all converted videos."""
    shutil.rmtree(playable_folder(), ignore_errors=True)


def make_playable(video: Path) -> Path:
    """Return a version of a video that every browser can play.

    The first time takes a few seconds, or more for long videos.

    Raises:
        ConversionError: If that isn't possible
    """
    try:
        info = video.stat()
        make_private_folder(playable_folder())
    except OSError as e:
        raise ConversionError(str(e)) from e
    name = hashlib.sha256(
        f"{video}\0{info.st_size}\0{info.st_mtime_ns}".encode()
    ).hexdigest()[:32]
    target = playable_folder() / f"{name}.mp4"
    with _lock:
        lock = _running.setdefault(name, threading.Lock())
    # Browsers ask for the same video several times at once
    with lock:
        try:
            if not target.is_file():
                with _slots:
                    _convert(video, target)
                _delete_oldest(keep=target)
            os.utime(target)  # It was needed now
        except OSError as e:
            raise ConversionError(str(e)) from e
    return target


def _convert(video: Path, target: Path) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".") as folder:
        output = Path(folder) / target.name
        command: List[str] = [
            *("ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(video)),
            # Only the first video, as the second one has no overlay
            *("-map", "0:v:0", "-map", "0:a:0?"),
            *("-c:v", "libx264", "-preset", "veryfast", "-crf", "20"),
            # H.264 in this format needs even sizes
            *("-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p"),
            *("-c:a", "aac", "-b:a", "160k"),
            # Can start before all is loaded
            *("-movflags", "+faststart"),
            str(output),
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=_TIMEOUT)
        except FileNotFoundError:
            raise ConversionError("ffmpeg is not installed") from None
        except subprocess.TimeoutExpired:
            raise ConversionError("ffmpeg timed out") from None
        if result.returncode or not output.is_file() or not output.stat().st_size:
            raise ConversionError(result.stderr.decode(errors="replace")[-500:])
        make_private_file(output)
        os.replace(output, target)


def _delete_oldest(keep: Path) -> None:
    """Delete the videos that were not needed for the longest time, if there are many."""
    videos = []
    for path in playable_folder().glob("*.mp4"):
        try:
            info = path.stat()
        except OSError:
            continue
        videos.append((info.st_mtime, info.st_size, path))
    total = sum(size for _, size, _ in videos)
    for _, size, path in sorted(videos):
        if total <= _MAX_BYTES:
            return
        if path != keep:
            path.unlink(missing_ok=True)
            total -= size
