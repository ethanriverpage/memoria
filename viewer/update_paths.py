"""memoria update-paths: tell the site that exports were moved."""

import argparse
import os
import sqlite3
import sys
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import Iterator, List

from viewer.locks import SITE_LOCK, Locked, database_job, file_lock
from viewer.pipeline.moving import PathCounts, change_prefix
from viewer.serve import default_data_dir


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memoria update-paths",
        description="Update the paths in the web interface after you moved exports. "
        "A path only changes if the file is at the new path and has the same size. "
        "Without --apply it only shows what would change. It never touches the files.",
    )
    parser.add_argument(
        "old", type=Path, metavar="OLD", help="Folder that the exports were in"
    )
    parser.add_argument(
        "new", type=Path, metavar="NEW", help="Where that folder is now"
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=os.environ.get("MEMORIA_DATA") or default_data_dir(),
        help="Data folder of memoria serve (default: %(default)s)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Change the paths. Stop memoria serve first",
    )
    return parser


def _absolute(path: Path) -> Path:
    # Not resolved: the old folder can be gone, and its paths have to match as they are
    return Path(os.path.abspath(path.expanduser()))


def _print_counts(name: str, counts: PathCounts, apply: bool) -> None:
    print(f"{name}:")
    print(f"  {'Changed' if apply else 'Would change'}: {counts.changed}")
    print(f"  Left alone, nothing at the new path: {counts.missing}")
    if counts.different:
        print(f"  Left alone, another size at the new path: {counts.different}")


@contextmanager
def _reserve(data: Path, database: Path) -> Iterator[None]:
    with file_lock(data / SITE_LOCK), database_job(database, "update-paths"):
        yield


def main(argv: List[str]) -> int:
    """Entry point of memoria update-paths."""
    args = _parser().parse_args(argv)
    data = Path(args.data).expanduser().resolve()
    database = data / "messages.db"
    if not database.is_file():
        print(f"There is no viewer data in {data}. Set --data.", file=sys.stderr)
        return 1
    old, new = _absolute(args.old), args.new.expanduser().resolve()
    if not new.is_dir():
        print(f"There is no folder {new}.", file=sys.stderr)
        return 1

    try:
        # The site has the first lock as long as it runs. An import can go on after that
        with _reserve(data, database) if args.apply else nullcontext():
            with closing(sqlite3.connect(database, isolation_level=None)) as db:
                db.execute("BEGIN IMMEDIATE" if args.apply else "BEGIN")
                counts = change_prefix(db, old, new, args.apply)
                db.execute("COMMIT" if args.apply else "ROLLBACK")
    except Locked as e:
        print(
            (
                "Messages are still being added. Wait until that is done."
                if e.job
                else "memoria serve is running with this data folder. Stop it first."
            ),
            file=sys.stderr,
        )
        return 1
    except sqlite3.Error as e:
        print(
            f"Nothing was changed, as the database can't be used: {e}", file=sys.stderr
        )
        return 1

    _print_counts("Attachments", counts["attachments"], args.apply)
    _print_counts("Exports", counts["exports"], args.apply)
    if not args.apply and any(c.changed for c in counts.values()):
        print("Nothing was changed yet. Stop memoria serve, then add --apply.")
    return 0
