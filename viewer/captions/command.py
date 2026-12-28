"""memoria captions: write the names of contacts into the captions in Immich."""

import argparse
import os
import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import List

from common.config.env import load_dotenv_file
from common.upload.caption_store import CaptionStore, OtherAccount
from common.upload.immich_api import ImmichAPIClient, ImmichAPIError
from common.upload.new_files import open_memory
from viewer.private import make_private_file
from viewer.serve import default_data_dir


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memoria captions",
        description="Replace phone numbers, addresses and usernames in the captions in "
        "Immich with the names of your contacts in the web interface. Without --apply "
        "it only shows what would change.",
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=os.environ.get("MEMORIA_DATA") or default_data_dir(),
        help="Data folder of memoria serve (default: %(default)s)",
    )
    parser.add_argument("--apply", action="store_true", help="Change the captions")
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--match-names",
        action="store_true",
        help="Also replace a name if exactly one contact on that platform has it",
    )
    action.add_argument(
        "--undo", action="store_true", help="Put the original captions back"
    )
    return parser


def _say_waiting() -> None:
    print("Waiting for an upload to finish")


def _write_report(path: Path, result) -> None:
    lines: List[str] = []
    for change in result.changes:
        lines += [f"Photo {change.asset_id}", change.before, "->", change.after, ""]
    if result.unclear:
        lines += ["Left alone, because only the name matches or several contacts do:"]
        lines += [f"  {text}" for text in sorted(result.unclear)] + [""]
    if result.unknown:
        lines += ["Left alone, because no contact matches:"]
        lines += [f"  {text}" for text in sorted(result.unknown)]
    make_private_file(path)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: List[str]) -> int:
    """Entry point of memoria captions."""
    args = _parser().parse_args(argv)
    data = Path(args.data).expanduser().resolve()
    database = data / "messages.db"
    if not database.is_file():
        print(f"There is no viewer data in {data}. Set --data.", file=sys.stderr)
        return 1
    load_dotenv_file(None)
    url, key = (os.environ.get(f"IMMICH_{n}") for n in ("INSTANCE_URL", "API_KEY"))
    if not url or not key:
        print("Set IMMICH_INSTANCE_URL and IMMICH_API_KEY.", file=sys.stderr)
        return 1
    try:
        from viewer.captions.people import Directory
        from viewer.captions.sync import sync, undo
        from viewer.db import init_database
    except ImportError:
        print(
            "This needs more packages: pip install -r requirements-viewer.txt",
            file=sys.stderr,
        )
        return 1

    immich = ImmichAPIClient(url, key, timeout=120)
    store = memory = None
    try:
        user_id = immich.get_user_id()
        make_private_file(data / "captions.db")
        store = CaptionStore(data / "captions.db", user_id)
        if args.apply:
            # Uploads have to know the original captions
            memory = open_memory(immich, url)
            memory.set_caption_file(data / "captions.db")
        # An upload at the same time could change the same captions
        with memory.exclusive(_say_waiting) if memory else nullcontext():
            if args.undo:
                result = undo(immich, store, apply=args.apply)
            else:
                init_database(database)
                result = sync(
                    immich, user_id, store, Directory(), args.match_names, args.apply
                )
    except OtherAccount:
        print(
            f"{data / 'captions.db'} belongs to another Immich account.",
            file=sys.stderr,
        )
        return 1
    except ImmichAPIError as e:
        print(f"Stopped, because Immich failed: {e}", file=sys.stderr)
        print("Captions that were already changed can be undone.", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as e:
        print(f"Stopped, because a file can't be used: {e}", file=sys.stderr)
        return 1
    finally:
        for file in (store, memory):
            if file:
                file.close()

    report = data / "caption-changes.txt"
    _write_report(report, result)
    # Only counts, since captions are private and output ends up in logs
    print(f"Captions checked: {result.captions}")
    if args.apply:
        print(f"Changed: {result.done}")
    else:
        print(f"Would change: {len(result.changes)}")
    if result.edited:
        print(f"Left alone, edited in Immich since: {result.edited}")
    if result.unclear:
        print(f"Names left alone, not clear who it is: {len(result.unclear)}")
    if result.unknown:
        print(f"Names left alone, no contact matches: {len(result.unknown)}")
    if result.gone:
        print(f"Not in Immich anymore: {result.gone}")
    if result.failed:
        print(f"Failed: {result.failed}")
    print(f"Before and after: {report}")
    if not args.apply and result.changes:
        print("Nothing has changed yet. Add --apply to do it.")
    return 1 if result.failed else 0
