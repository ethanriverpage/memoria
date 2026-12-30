"""memoria runs: start, list, follow and cancel runs of the site."""

import argparse
import getpass
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import requests

from viewer.auth import COOKIE, Authenticator
from viewer.serve import default_data_dir

DEFAULT_URL = "http://127.0.0.1:8000"

_POLL_SECONDS = 1.0
_TIMEOUT_SECONDS = 60
# Looking into large exports for the first time takes a while
_EXPORTS_TIMEOUT_SECONDS = 600
_SESSION_SECONDS = 3600
_THIS_COMPUTER = ("127.0.0.1", "localhost", "::1")

_STATES = {
    "queued": "Waiting",
    "running": "Running",
    "succeeded": "Processed",
    "failed": "Failed",
    "cancelled": "Cancelled",
    "interrupted": "Interrupted",
}
_UPLOADS = {
    "complete": "uploaded",
    "incomplete": "upload incomplete",
    "not_attempted": "not uploaded",
}


class SiteError(Exception):
    """The site can't do something. The message is meant for the user."""


class NoAnswer(SiteError):
    """The site can't be reached."""


class Site:
    """The API of a running site."""

    def __init__(self, url: str, data: Path):
        """Prepare to use a site.

        Args:
            url: Its address.
            data: Its data folder. Who can read that needs no password for a site on
                this computer.
        """
        self._url = url.rstrip("/")
        self._password_file = data / "password.json"
        self._is_local = urlsplit(self._url).hostname in _THIS_COMPUTER
        self._session = requests.Session()
        if self._is_local:
            self._session.trust_env = False  # Proxies are for other computers

    def get(self, path: str, timeout: float = _TIMEOUT_SECONDS) -> Dict[str, Any]:
        """Return the answer to a GET request."""
        return self._request("GET", path, None, timeout)

    def post(self, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Return the answer to a POST request."""
        return self._request("POST", path, body, _TIMEOUT_SECONDS)

    def _request(
        self, method: str, path: str, body: Optional[Dict[str, Any]], timeout: float
    ) -> Dict[str, Any]:
        response = self._send(method, path, body, timeout)
        if response.status_code == 401:  # Also if the session ends meanwhile
            self._sign_in()
            response = self._send(method, path, body, timeout)
        return self._read(response)

    def _send(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: float = _TIMEOUT_SECONDS,
    ) -> requests.Response:
        try:
            return self._session.request(
                method,
                self._url + path,
                json=body,
                timeout=timeout,
                # The password must not end up at another address
                allow_redirects=False,
            )
        except (requests.ConnectionError, requests.Timeout):
            raise NoAnswer(
                f"No site answers at {self._url}. Start memoria serve, or set --url."
            ) from None
        except requests.RequestException:
            raise SiteError(f"{self._url} is not a valid address.") from None

    def _read(self, response: requests.Response) -> Dict[str, Any]:
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if response.ok and isinstance(answer, dict):
            return answer
        detail = answer.get("detail") if isinstance(answer, dict) else None
        if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
            detail = detail["error"].get("message")
        if not isinstance(detail, str):
            detail = (
                f"{self._url} gave an unexpected answer ({response.status_code}). "
                "Check --url."
            )
        raise SiteError(detail)

    def _sign_in(self) -> None:
        self._session.cookies.clear()
        if self._is_local:
            try:
                token = Authenticator(self._password_file).new_session(_SESSION_SECONDS)
            except (OSError, ValueError, KeyError):
                pass  # The site uses another data folder, or that of another user
            else:
                self._session.cookies.set(COOKIE, token)
                if self._read(self._send("GET", "/api/auth/status")).get("signed_in"):
                    return
                self._session.cookies.clear()
        try:
            password = getpass.getpass(f"Password for {self._url}: ")
        except EOFError:
            raise SiteError("The site needs its password.") from None
        self._read(self._send("POST", "/api/auth/sign-in", {"password": password}))


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--url",
        default=argparse.SUPPRESS,
        help=f"Address of the web interface (default: {DEFAULT_URL})",
    )
    common.add_argument(
        "--data",
        type=Path,
        default=argparse.SUPPRESS,
        help="Data folder of memoria serve. With it, a site on this computer doesn't "
        "ask for its password",
    )
    parser = argparse.ArgumentParser(
        prog="memoria runs",
        description="Start, list, follow and cancel runs of the web interface, which has "
        "to be running. Without a command, it lists the runs.",
        parents=[common],
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    listing = commands.add_parser("list", parents=[common], help="List the runs")
    listing.add_argument(
        "--limit",
        type=int,
        choices=range(1, 101),
        default=20,
        metavar="NUMBER",
        help="Most runs to list, up to 100 (default: %(default)s)",
    )

    commands.add_parser(
        "exports", parents=[common], help="List the exports that a run can use"
    )

    start = commands.add_parser(
        "start", parents=[common], help="Start a run for each of the given exports"
    )
    start.add_argument(
        "exports", nargs="+", metavar="EXPORT", help='Name, as "exports" shows it'
    )
    start.add_argument(
        "--upload", action="store_true", help="Upload the processed files to Immich"
    )
    start.add_argument(
        "--add-to-viewer",
        action="store_true",
        help="Add the messages and media to the web interface too",
    )
    start.add_argument(
        "--no-process",
        dest="process",
        action="store_false",
        help="Don't process photos and videos. Needs --add-to-viewer",
    )
    start.add_argument(
        "--follow", action="store_true", help="Show what the runs do until they are over"
    )

    for name, text in (
        ("follow", "Show what a run does until it is over"),
        ("cancel", "Cancel a run. Its output so far is kept"),
    ):
        command = commands.add_parser(name, parents=[common], help=text)
        command.add_argument("run", metavar="RUN", help='ID, as "list" shows it')
    return parser


def main(argv: List[str]) -> int:
    """Entry point of memoria runs."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "start" and not args.process:
        if args.upload:
            parser.error("--upload needs processed files, so not --no-process")
        if not args.add_to_viewer:
            parser.error("--no-process needs --add-to-viewer")
    data = getattr(args, "data", None) or os.environ.get("MEMORIA_DATA")
    site = Site(
        getattr(args, "url", DEFAULT_URL),
        Path(data or default_data_dir()).expanduser().resolve(),
    )
    try:
        if args.command == "exports":
            return _list_exports(site)
        if args.command == "start":
            return _start(site, args)
        if args.command == "follow":
            return _follow(site, [args.run])
        if args.command == "cancel":
            return _cancel(site, args.run)
        return _list(site, getattr(args, "limit", 20))
    except SiteError as e:
        print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
        return 130


def _list(site: Site, limit: int) -> int:
    runs = site.get(f"/api/runs?limit={limit}")["runs"]
    if not runs:
        print("No runs yet.")
    for run in runs:
        print(f"{run['id']}  {_format_time(run['created_at'])}  {_describe(run)}")
    return 0


def _list_exports(site: Site) -> int:
    exports = site.get("/api/runs/exports", _EXPORTS_TIMEOUT_SECONDS)["exports"]
    if not exports:
        print("There are no exports.")
    for item in exports:
        last = item["last_run"]
        if last:
            status = _describe_status(last)
        else:
            status = "Not processed" if item["can_process"] else "Nothing to process"
        added = (item["messages"] or {}).get("added")
        print(f"{item['name']}: {status}" + (f", {added:,} in the viewer" if added else ""))
    return 0


def _start(site: Site, args: argparse.Namespace) -> int:
    ids = []
    # As on the page, each gets its own run, so that its files go to its own albums
    for name in dict.fromkeys(args.exports):
        body = {
            "exports": [name],
            "messages": args.add_to_viewer,
            "process": args.process,
            "upload": args.upload,
        }
        try:
            run = site.post("/api/runs", body)
        except SiteError as e:
            raise SiteError(f"{name}: {e}") from None
        ids.append(run["id"])
        print(f"{run['id']}  {name}", flush=True)
    return _follow(site, ids) if args.follow else 0


def _cancel(site: Site, id: str) -> int:
    run = site.post(f"/api/runs/{_check_id(id)}/cancel")
    # One that has started needs a moment
    print("Cancelled." if run["state"] == "cancelled" else "The run is being stopped.")
    return 0


def _follow(site: Site, ids: List[str]) -> int:
    """Show what runs do, one after the other. Returns 1 if one didn't succeed."""
    try:
        return max([_follow_one(site, _check_id(id)) for id in ids])
    except KeyboardInterrupt:
        print("\nNot following anymore. The site goes on with it.")
        return 130


def _follow_one(site: Site, id: str) -> int:
    shown = None
    while True:
        try:
            run = site.get(f"/api/runs/{id}")
        except NoAnswer:
            if shown is None:
                raise
            text = "The site isn't answering. Trying again."
        else:
            if run["state"] not in ("queued", "running"):
                return _show_result(run)
            text = _describe_activity(run)
        if text != shown:
            print(text, flush=True)
            shown = text
        time.sleep(_POLL_SECONDS)


def _show_result(run: Dict[str, Any]) -> int:
    print(_describe(run))
    messages = run["messages"] or {}
    for text in dict.fromkeys(
        (run["message"], messages.get("message"), messages.get("error"))
    ):
        if text:
            print(text)
    files = run["progress"]["files"]
    if files["total"]:
        print(f"Files: {files['succeeded']:,} processed, {files['failed']:,} failed")
    if messages:
        print(
            f"Viewer: {messages['added']:,} added, {messages['skipped']:,} there already, "
            f"{messages['failed']:,} failed"
        )
    if run["output"]:
        print(f"Output: {run['output']}")
    is_ok = (
        run["state"] == "succeeded"
        and run["upload_result"] not in ("incomplete", "not_attempted")
        and messages.get("state") in (None, "succeeded")
    )
    return 0 if is_ok else 1


def _describe_activity(run: Dict[str, Any]) -> str:
    """Say what a run does now. Leaves out counts, which change all the time."""
    if run["cancelling"]:
        return "Stopping"
    if run["state"] == "queued":
        ahead = run["runs_ahead"]
        return f"Waiting for {ahead} other run{'s'[: ahead != 1]}" if ahead else "Waiting"
    if (run["messages"] or {}).get("state") == "running":
        return "Adding to the viewer"
    current = run["progress"]["current"]
    if current:
        parts = (current["export"], current["processor"], current["action"])
        return ": ".join(part for part in parts if part)
    uploads = [u for u in run["progress"]["uploads"] if u["status"] == "running"]
    return f"Uploading to {uploads[-1]['album']}" if uploads else "Running"


def _describe(run: Dict[str, Any]) -> str:
    names = ", ".join(run["exports"]) or "Matched Snapchat videos"
    where = " (command line)" if run["from_command_line"] else ""
    return f"{names}{where}: {_describe_status(run)}"


def _describe_status(run: Dict[str, Any]) -> str:
    """Say how a run is or went, in a few words."""
    if run["cancelling"]:
        return "Stopping"
    messages = run["messages"]
    if not run["process"] and run["state"] == "succeeded":
        return "Added to the viewer"
    status = _STATES[run["state"]]
    if run["upload_of"] and run["state"] == "succeeded":
        status = "Uploaded"
    elif run["upload_result"] in _UPLOADS:
        status += f", {_UPLOADS[run['upload_result']]}"
    if run["files_missing"]:
        status += f", {run['files_missing']:,} missing in Immich"
    if run["process"] and messages and run["state"] not in ("queued", "running"):
        is_added = messages["state"] == "succeeded"
        status += ", added to the viewer" if is_added else ", not added to the viewer"
    return status


def _format_time(text: str) -> str:
    return f"{datetime.fromisoformat(text).astimezone():%Y-%m-%d %H:%M}"


def _check_id(id: str) -> str:
    # It becomes a part of the address
    if not id.replace("_", "").isalnum():
        raise SiteError("That is not the ID of a run.")
    return id
