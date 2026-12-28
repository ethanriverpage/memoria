"""memoria serve: run the web interface."""

import argparse
import getpass
import os
import sys
from pathlib import Path

from viewer.auth import Authenticator, set_password


def _default_data_dir() -> Path:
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
        default=os.environ.get("MEMORIA_DATA") or _default_data_dir(),
        help="Folder for the database and the password (default: %(default)s)",
    )
    parser.add_argument(
        "--exports",
        type=Path,
        help="Folder with exports to browse, sorted into folders such as "
        "imessage/ and instagram/ (default: DATA/import)",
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

    data.mkdir(parents=True, exist_ok=True)
    exports = args.exports or data / "import"
    os.environ["DATABASE_PATH"] = str(data / "messages.db")
    os.environ["IMPORT_ROOT"] = str(exports.expanduser().resolve())

    from viewer.api.server import app
    from viewer.site import create_site

    authenticator = None if args.no_login else Authenticator(password_file)
    uvicorn.run(
        create_site(app, authenticator),
        host=args.host,
        port=args.port,
        access_log=False,
    )
    return 0
