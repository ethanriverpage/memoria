"""memoria captions: write the names of contacts into the captions in Immich."""

import argparse
import json
import os
import signal
import sqlite3
import sys
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from typing import List
from uuid import uuid4

from common.config.env import load_dotenv_file
from common.upload.caption_store import CaptionStore, OtherAccount
from common.upload.immich_api import ImmichAPIClient, ImmichAPIError
from common.upload.new_files import open_memory
from viewer.captions import status as states
from viewer.captions.status import AlreadyRunning, StatusWriter, only_one
from viewer.immich import saved_variables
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
    # So that the site knows which one it started
    parser.add_argument("--status-id", help=argparse.SUPPRESS)
    return parser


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


def _write_for_site(data: Path, result) -> None:
    renames = [
        {"text": text, "name": name, **asdict(rename)}
        for (text, name), rename in result.renames.items()
    ]
    names = {
        "renames": sorted(renames, key=lambda r: (-r["captions"], r["name"])),
        "unclear": sorted(result.unclear),
        "unknown": sorted(result.unknown),
    }
    make_private_file(data / states.NAMES_FILE)
    (data / states.NAMES_FILE).write_text(json.dumps(names), encoding="utf-8")


def main(argv: List[str]) -> int:
    """Entry point of memoria captions."""
    args = _parser().parse_args(argv)
    data = Path(args.data).expanduser().resolve()
    database = data / "messages.db"
    if not database.is_file():
        print(f"There is no viewer data in {data}. Set --data.", file=sys.stderr)
        return 1
    load_dotenv_file(None)
    os.environ.update(saved_variables(data, os.environ))
    url, key = (os.environ.get(f"IMMICH_{n}") for n in ("INSTANCE_URL", "API_KEY"))
    if not url or not key:
        print(
            "Set IMMICH_INSTANCE_URL and IMMICH_API_KEY, or connect Immich in the "
            "settings of the web interface.",
            file=sys.stderr,
        )
        return 1
    try:
        import viewer.captions.sync  # noqa: F401
    except ImportError:
        print(
            "This needs more packages: pip install -r requirements-viewer.txt",
            file=sys.stderr,
        )
        return 1

    stop = _Stop()
    if args.status_id:
        # Ignored if the site was started in the background of a shell
        signal.signal(signal.SIGINT, stop.request)
    action = "undo" if args.undo else "apply"
    if not args.apply:
        action = "preview_undo" if args.undo else "preview"
    try:
        with only_one(data):
            status = StatusWriter(
                data,
                args.status_id or f"captions_{uuid4().hex[:12]}",
                action,
                args.match_names,
            )
            try:
                immich = ImmichAPIClient(url, key, timeout=120)
                return _run(args, data, immich, status, stop)
            except KeyboardInterrupt:
                status.finish(states.CANCELLED)
                print("Stopped. Captions that were already changed can be undone.")
                return 130
    except AlreadyRunning:
        print("memoria captions is already running.", file=sys.stderr)
        return 1


class _Stop:
    """Remembers that the site asked to stop.

    Python drops the exception if the signal comes while it cleans up an object.
    """

    def __init__(self) -> None:
        self._is_requested = False

    def request(self, *_: object) -> None:
        self._is_requested = True
        raise KeyboardInterrupt

    def check(self) -> None:
        if self._is_requested:
            raise KeyboardInterrupt


def _run(
    args: argparse.Namespace,
    data: Path,
    immich: ImmichAPIClient,
    status: StatusWriter,
    stop: _Stop,
) -> int:
    from viewer.captions.people import Directory
    from viewer.captions.sync import sync, undo
    from viewer.db import init_database

    def on_wait() -> None:
        print("Waiting for an upload to finish")
        status.update(state=states.WAITING)

    def on_progress(result, done: int, total: int) -> None:
        stop.check()
        status.update(done=done, total=total, changed=result.done)

    store = memory = None
    try:
        user_id = immich.get_user_id()
        make_private_file(data / "captions.db")
        store = CaptionStore(data / "captions.db", user_id)
        if args.apply:
            # Uploads have to know the original captions
            memory = open_memory(immich, os.environ["IMMICH_INSTANCE_URL"])
            memory.set_caption_file(data / "captions.db")
        # An upload at the same time could change the same captions
        with memory.exclusive(on_wait) if memory else nullcontext():
            status.update(state=states.RUNNING)
            if args.undo:
                result = undo(immich, store, args.apply, on_progress)
            else:
                init_database(data / "messages.db")
                result = sync(
                    immich,
                    user_id,
                    store,
                    Directory(),
                    args.match_names,
                    args.apply,
                    on_progress,
                )
        report = data / "caption-changes.txt"
        _write_report(report, result)
        _write_for_site(data, result)
    except OtherAccount:
        status.finish(states.FAILED, "other_account")
        print(
            f"{data / 'captions.db'} belongs to another Immich account.",
            file=sys.stderr,
        )
        return 1
    except ImmichAPIError as e:
        refused = e.status_code in (401, 403)
        status.finish(
            states.FAILED, "immich_refused" if refused else "immich_unavailable"
        )
        print(f"Stopped, because Immich failed: {e}", file=sys.stderr)
        print("Captions that were already changed can be undone.", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as e:
        status.finish(states.FAILED, "file_problem")
        print(f"Stopped, because a file can't be used: {e}", file=sys.stderr)
        return 1
    finally:
        for file in (store, memory):
            if file:
                file.close()

    status.finish(
        states.FINISHED,
        changed=result.done,
        counts={
            "captions": result.captions,
            "changes": len(result.changes),
            "edited": result.edited,
            "unclear": len(result.unclear),
            "unknown": len(result.unknown),
            "gone": result.gone,
            "failed": result.failed,
        },
    )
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
