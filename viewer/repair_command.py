"""memoria repair-instagram: remove Instagram messages that were added twice."""

import argparse
import os
import sys
from pathlib import Path
from typing import List

from viewer.serve import default_data_dir


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memoria repair-instagram",
        description="Older versions added Instagram messages again if a newer export "
        "had other names. This joins the conversations that were split, and removes "
        "the duplicates. Without --apply it only counts what would change. Stop the "
        "site first.",
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=os.environ.get("MEMORIA_DATA") or default_data_dir(),
        help="Data folder of memoria serve (default: %(default)s)",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Make a backup, and repair the database"
    )
    return parser


def main(argv: List[str]) -> int:
    """Entry point of memoria repair-instagram."""
    args = _parser().parse_args(argv)
    database = Path(args.data).expanduser().resolve() / "messages.db"
    if not database.is_file():
        print(
            f"There is no viewer data in {database.parent}. Set --data.",
            file=sys.stderr,
        )
        return 1
    try:
        from viewer.pipeline.instagram_repair import RepairError, repair
    except ImportError:
        print(
            "This needs more packages: pip install -r requirements-viewer.txt",
            file=sys.stderr,
        )
        return 1
    try:
        report = repair(database, apply=args.apply)
    except RepairError as e:
        print(f"{e}. Nothing changed.", file=sys.stderr)
        return 1
    if not report.needed:
        print("Nothing to repair.")
        return 0

    print("Repaired:" if args.apply else "This would change:")
    for label, count in (
        ("Instagram messages that stay", report.messages),
        ("Duplicates to remove", report.duplicates),
        ("Split conversations to join", report.conversations_joined),
        ("Files to move to the message that stays", report.files_moved),
        ("Contacts to merge after a new name", report.contacts_merged),
    ):
        print(f"  {label}: {count:,}")
    print("Left alone:")
    print(f"  Similar messages that may be different: {report.similar_kept:,}")
    print(f"  Folders whose number is too short to be sure: {report.short_numbers:,}")
    if args.apply:
        print(f"The database from before is in {report.backup}")
    else:
        print("Nothing changed yet. Stop the site, then run this again with --apply.")
    return 0
