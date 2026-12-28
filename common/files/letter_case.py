"""Find files whose name on disk differs in letter case from a recorded name.

Macs and iPhones usually ignore letter case, so a database can say IMG_1.mov for a file
that is called IMG_1.MOV. Most other systems treat those as two different files.
"""

import os
import unicodedata
from pathlib import Path
from typing import Optional


def find_file(path: Path) -> Optional[Path]:
    """Find a file by its path, whatever the letter case of its name.

    Args:
        path: Where the file should be. Only its name can differ, not its folder.

    Returns:
        The path with the name that the file has on disk, or None if there is no such
        file, or if several files fit and none has exactly this name.
    """
    try:
        names = os.listdir(path.parent)
    except OSError:
        return None
    if path.name in names:
        return path if path.exists() else None
    wanted = _fold(path.name)
    found = [path.with_name(name) for name in names if _fold(name) == wanted]
    return found[0] if len(found) == 1 and found[0].exists() else None


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()
