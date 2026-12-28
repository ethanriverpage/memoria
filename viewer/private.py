"""Keep the data of the site from other users of the computer."""

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def make_private_folder(path: Path) -> None:
    """Create a folder only the user can open, or take the access of others away."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.mkdir(mode=0o700, exist_ok=True)
    _restrict(path, 0o700)


def make_private_file(path: Path) -> None:
    """Create a file only the user can read, or take the access of others away."""
    # With the right permissions from the start, not only afterwards
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    _restrict(path, 0o600)


def _restrict(path: Path, mode: int) -> None:
    try:
        if path.stat().st_mode & 0o777 != mode:
            path.chmod(mode)
    except OSError as e:
        # Some drives have no permissions, and the owner can be someone else
        logger.warning(
            "Other users of this computer may be able to read %s: %s", path, e.strerror
        )
