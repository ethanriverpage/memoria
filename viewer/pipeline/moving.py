"""Update the database after exports were moved to another folder.

Attachments, and other photos and videos, are not copied into the database: it has the
paths of their files. So they have to be updated if the exports get another place. This
never touches the files.
"""

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class PathCounts:
    """What became of the paths in a column."""

    changed: int = 0
    missing: int = 0  # There is nothing at the new path
    different: int = 0  # Something else is there, or its size can't be compared


def is_same_export(old: Path, new: Path) -> bool:
    """Whether an export was moved, linked or copied from one path to the other.

    Args:
        old: Where it was imported from.
        new: A folder with an export for the same platform and with the same name.
    """
    try:
        if not old.exists() or old.samefile(new):
            return True
    except OSError:
        return False
    return _list_files(old) == _list_files(new)


def _list_files(export: Path) -> Dict[str, int]:
    """Return the files of an export with their sizes."""
    files = {}
    for folder, folders, names in os.walk(export):
        folders[:] = [name for name in folders if not name.startswith(".")]
        for name in names:
            path = Path(folder, name)
            # Such as .DS_Store, and what SQLite left next to a database
            if name.startswith(".") or name.endswith("-shm"):
                continue
            size = _size(path)
            if name.endswith("-wal") and not size:
                continue
            files[str(path.relative_to(export))] = -1 if size is None else size
    return files


def _size(path: Path) -> Optional[int]:
    """Return the size of a file, or None if there is no such file."""
    try:
        return path.stat().st_size if path.is_file() else None
    except OSError:
        return None


def change_prefix(
    db: sqlite3.Connection, old: Path, new: Path, apply: bool
) -> Dict[str, PathCounts]:
    """Replace the beginning of paths, where the file is at the new path.

    Args:
        db: Connection to the database of the site. This doesn't commit.
        old: Folder that the exports were in, or one of the exports.
        new: Where that folder is now.
        apply: Whether to change the paths, or only count them.

    Returns:
        Counts for "attachments", which includes other photos and videos, and "exports"
    """
    counts = {"attachments": PathCounts(), "exports": PathCounts()}
    changes: List[Tuple[str, str, str, str]] = []
    for table in ("attachments", "media_items"):
        for id, path, size in _select(db, table, "source_path, size_bytes", old):
            target = _replace(path, old, new)
            found = _size(target)
            if size is None:  # It was missing when it was imported
                size = _size(Path(path))
            if found is None:
                counts["attachments"].missing += 1
            elif found != size:
                counts["attachments"].different += 1
            else:
                counts["attachments"].changed += 1
                changes.append((table, "source_path", str(target), id))
    for id, path in _select(db, "exports", "full_path", old):
        target = _replace(path, old, new)
        if target.is_dir():
            counts["exports"].changed += 1
            changes.append(("exports", "full_path", str(target), id))
        else:
            counts["exports"].missing += 1
    if apply:
        for table, column, path, id in changes:
            db.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", (path, id))
    return counts


def _select(db: sqlite3.Connection, table: str, columns: str, folder: Path) -> list:
    """List the rows with a path in a folder, or with that of the folder itself."""
    # Databases from before a table was added get it when the site starts
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
        return []
    path = columns.split(",")[0]
    inside = str(folder).rstrip(os.sep) + os.sep
    return db.execute(
        # Not LIKE, as names can have its wildcards
        f"SELECT id, {columns} FROM {table}"
        f" WHERE {path} = ? OR substr({path}, 1, ?) = ?",
        (str(folder), len(inside), inside),
    ).fetchall()


def _replace(path: str, old: Path, new: Path) -> Path:
    return new / Path(path).relative_to(old)
