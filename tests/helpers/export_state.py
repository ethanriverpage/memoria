"""Compare folders before and after, to see whether something wrote to them."""

import hashlib
from pathlib import Path
from typing import Dict, Tuple


def snapshot(folder: Path) -> Dict[str, Tuple[int, str]]:
    """Return every path in a folder with its time of change and its content."""
    return {
        str(path.relative_to(folder)): (
            path.stat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "",
        )
        for path in sorted([folder, *folder.rglob("*")])
    }
