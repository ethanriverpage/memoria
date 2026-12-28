"""Copies of the sample exports that never use the network.

The Discord sample links to Discord's servers. In a copy made here, those links point
to local files instead, which the downloader supports as well. Always use a copy for
runs of the samples, also by hand:

    python -m tests.helpers.sample_exports DEST
"""

import re
import shutil
import sys
from itertools import cycle
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import unquote

SAMPLES = Path(__file__).resolve().parents[2] / "fixtures/exports"
SAMPLE_NAMES = sorted(p.name for p in SAMPLES.iterdir() if p.is_dir())

_CDN_URL = re.compile(r"https?://cdn\.discordapp\.com/[^\s\"\\]+")


def copy_sample_exports(dest: Path, names: Optional[Iterable[str]] = None) -> Path:
    """Copy sample exports into a folder.

    Args:
        dest: Folder to put the exports in. Also gets a hidden folder with the files
            that Discord links point to.
        names: Which samples to copy. All by default.

    Returns:
        dest
    """
    for name in SAMPLE_NAMES if names is None else names:
        shutil.copytree(SAMPLES / name, dest / name)
        if name.startswith("discord-"):
            _use_local_attachments(dest / name, dest / ".discord-attachments")
    return dest


def _has_format(path: Path, suffix: str) -> bool:
    start = path.read_bytes()[:12]
    if suffix in (".mp4", ".mov"):
        return start[4:8] == b"ftyp"
    return start.startswith({".jpg": b"\xff\xd8", ".png": b"\x89PNG", ".gif": b"GIF8"}[suffix])


def _use_local_attachments(export: Path, media: Path) -> None:
    """Point the attachment links of a Discord export to local files."""
    samples = {}
    for suffix in (".jpg", ".png", ".mp4", ".mov", ".gif"):
        # Some samples have the wrong extension. Several files, as equal ones are merged
        found = sorted(
            p
            for p in SAMPLES.rglob("*")
            if p.suffix.lower() == suffix and _has_format(p, suffix)
        )
        samples[suffix] = cycle(found) if found else None
    count = 0

    def local(match: "re.Match[str]") -> str:
        nonlocal count
        count += 1
        name = Path(unquote(match[0].split("?")[0])).name
        source = samples.get(Path(name).suffix.lower())
        target = media / str(count) / name
        target.parent.mkdir(parents=True)
        if source is None:
            target.write_bytes(b"sample")
        else:
            shutil.copy(next(source), target)
        return target.resolve().as_uri()

    for path in sorted(export.rglob("*")):
        if path.suffix.lower() in (".json", ".csv"):
            text = path.read_text(encoding="utf-8")
            if _CDN_URL.search(text):
                path.write_text(_CDN_URL.sub(local, text), encoding="utf-8")


if __name__ == "__main__":
    print(copy_sample_exports(Path(sys.argv[1])))
