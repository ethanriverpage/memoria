"""memoria serve: run the web interface."""

import argparse
import getpass
import os
import sys
from pathlib import Path
from typing import Optional

from viewer.auth import Authenticator, set_password
from viewer.private import make_private_folder


def default_data_dir() -> Path:
    """Return the data folder that is used unless --data is set."""
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "memoria"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memoria serve",
        description="Browse your messages and run memoria from a web page.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Address to listen on")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--data",
        type=Path,
        default=os.environ.get("MEMORIA_DATA") or default_data_dir(),
        help="Folder for the database and the password (default: %(default)s)",
    )
    parser.add_argument(
        "--exports",
        type=Path,
        help="Folder with the exports to read messages from, one folder per export. They can also "
        "be sorted into folders such as imessage/ and instagram/ (default: the folder "
        "of --run-exports, or else DATA/import)",
    )
    parser.add_argument(
        "--run-exports",
        type=Path,
        metavar="DIR",
        help="Folder with the exports that can be processed from the web page, and "
        "whose messages can be added to it. Processing needs --run-output and a "
        "password",
    )
    parser.add_argument(
        "--run-output",
        type=Path,
        metavar="DIR",
        help="Existing folder for the output of these runs. Each run gets its own "
        "folder in it",
    )
    parser.add_argument(
        "--older-output",
        type=Path,
        metavar="DIR",
        help="Folder with output that you made on the command line. The web page then "
        "offers to match its unclear Snapchat overlays, which changes the files in "
        "it. Needs a password",
    )
    login = parser.add_mutually_exclusive_group()
    login.add_argument(
        "--set-password",
        action="store_true",
        help="Choose the password for the web page, then exit",
    )
    login.add_argument(
        "--no-login",
        action="store_true",
        help="Let everyone who can open the page read everything",
    )
    return parser


def _ask_password(path: Path) -> int:
    password = getpass.getpass("New password: ")
    if password != getpass.getpass("Repeat it: "):
        print("The passwords are different. Nothing changed.", file=sys.stderr)
        return 1
    try:
        set_password(path, password)
    except ValueError as e:
        print(f"{e}. Nothing changed.", file=sys.stderr)
        return 1
    print("Password saved. Restart memoria serve if it is running.")
    return 0


def _overlap(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def _set_up_runs(
    data: Path,
    exports: Optional[Path],
    output: Optional[Path],
    login: bool,
    messages: Path,
    older_output: Optional[Path] = None,
) -> object:
    """Return the manager for runs. Without some of the options, it only adds messages."""
    from viewer.runs.manager import RunManager, RunsOff
    from viewer.runs.messages import MessageFolder

    off = None
    if exports is None or output is None:
        off = RunsOff(
            "NOT_SET_UP",
            "Processing is off. To turn it on, start memoria serve with "
            "--run-exports and --run-output.",
        )
    elif not login:
        off = RunsOff(
            "LOGIN_OFF",
            "Processing is off because the site has no password. Start memoria serve "
            "without --no-login to use it.",
        )
    if sys.platform == "win32":
        off = RunsOff("NOT_SUPPORTED", "Processing is not available on Windows.")
    # The same file that the command line would use here
    env_file = Path.cwd() / ".env"
    return RunManager(
        data,
        exports,
        output,
        env_file=env_file,
        messages=MessageFolder(messages),
        processing_off=off,
        detached=sys.platform != "win32",
        # Without a password, nobody should be able to change files
        older_output=older_output if login else None,
        linked_output=older_output,
        # And nobody should read the names of files
        show_names=login,
    )


def _set_up_captions(data: Path, login: bool) -> object:
    """Return what writes names into captions, or why there is nothing."""
    from viewer.api.routes.runs import RunsOff
    from viewer.captions.jobs import CaptionJobs

    if not login:
        return RunsOff(
            "LOGIN_OFF",
            "This is off because the site has no password. Start memoria serve "
            "without --no-login to use it.",
        )
    if sys.platform == "win32":
        return RunsOff("NOT_SUPPORTED", "This is not available on Windows.")
    return CaptionJobs(data, Path.cwd())


def _set_up_immich(data: Path, login: bool) -> object:
    """Return the settings for Immich, which need a password to be seen or changed."""
    from viewer.immich import ImmichSettings
    from viewer.runs.manager import RunsOff

    off = None
    if not login:
        off = RunsOff(
            "LOGIN_OFF",
            "This can't be changed here because the site has no password. Start memoria "
            "serve without --no-login to use it.",
        )
    if sys.platform == "win32":
        off = RunsOff("NOT_SUPPORTED", "Uploads from here don't work on Windows.")
    return ImmichSettings(data, Path.cwd() / ".env", off)


def main(argv: list[str]) -> int:
    """Entry point of memoria serve."""
    args = _parser().parse_args(argv)
    data = args.data.expanduser().resolve()
    password_file = data / "password.json"

    if args.set_password:
        return _ask_password(password_file)
    if not args.no_login and not password_file.exists():
        print(
            "Choose a password first: memoria serve --set-password",
            file=sys.stderr,
        )
        return 1

    run_exports = args.run_exports and args.run_exports.expanduser().resolve()
    run_output = args.run_output and args.run_output.expanduser().resolve()
    if run_exports and run_output and _overlap(run_exports, run_output):
        print(
            "--run-exports and --run-output must be separate folders",
            file=sys.stderr,
        )
        return 1
    older_output = args.older_output and args.older_output.expanduser().resolve()
    for option, folder in (("exports", run_exports), ("output", run_output)):
        if older_output and folder and _overlap(older_output, folder):
            print(
                f"--older-output and --run-{option} must be separate folders",
                file=sys.stderr,
            )
            return 1

    try:
        import uvicorn
        import fastapi  # noqa: F401
    except ImportError:
        print(
            "The web interface needs more packages: "
            "pip install -r requirements-viewer.txt",
            file=sys.stderr,
        )
        return 1

    make_private_folder(data)
    exports = (args.exports or run_exports or data / "import").expanduser().resolve()
    os.environ["DATABASE_PATH"] = str(data / "messages.db")
    os.environ["IMPORT_ROOT"] = str(exports)

    from viewer.api.server import app
    from viewer.site import create_site

    app.state.runs = _set_up_runs(
        data, run_exports, run_output, not args.no_login, exports, older_output
    )
    app.state.captions = _set_up_captions(data, not args.no_login)
    app.state.immich = _set_up_immich(data, not args.no_login)
    authenticator = None if args.no_login else Authenticator(password_file)
    uvicorn.run(
        create_site(app, authenticator),
        host=args.host,
        port=args.port,
        access_log=False,
    )
    return 0
