"""The connection to Immich and how to upload, as set on the page.

Uploads, checks and captions read these from the environment and from .env. What is set
there wins, and what was saved on the page only fills in the rest.

The key is kept in a file of its own that only the user can read. It is never sent back
to the page or logged, and other processes get it through their environment.
"""

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlsplit

import requests

from common.config.env import read_dotenv_file
from common.config.runtime import parse_bool_env, parse_int_env
from viewer.addresses import localhost_hint, normalize_address
from viewer.private import make_private_file, make_private_folder

logger = logging.getLogger(__name__)

SETTINGS_FILE = "immich.json"

URL = "IMMICH_INSTANCE_URL"
KEY = "IMMICH_API_KEY"
CONCURRENCY = "IMMICH_UPLOAD_CONCURRENCY"
TAG_PLATFORMS = "IMMICH_TAG_PLATFORMS"

DEFAULT_CONCURRENCY = 4
MAX_CONCURRENCY = 16

# What uploads, checks and captions need, by the names that Immich shows
PERMISSIONS = (
    "user.read",
    "server.about",
    "asset.statistics",
    "asset.read",
    "asset.upload",
    "asset.update",
    "album.read",
    "album.create",
    "albumAsset.create",
    "tag.read",
    "tag.create",
    "tag.asset",
)

_TIMEOUT = (5, 30)  # Seconds to connect, and between bytes


class ImmichError(Exception):
    """Immich can't be used like this. The message is meant for the user."""


class SetInEnvironment(Exception):
    """A value can't be changed here, as the one in the environment wins."""


def normalize_url(url: str) -> str:
    """Return the address of Immich without /api. Raises ValueError."""
    url = normalize_address(url, "https://immich.example.com")
    return url.removesuffix("/api").rstrip("/")


def saved_variables(data: Path, settings: Mapping[str, str]) -> Dict[str, str]:
    """Return the variables that were saved on the page and that the settings lack.

    Args:
        data: Data folder of the site.
        settings: Variables from the environment and .env. Empty ones count as not set.

    Returns:
        Variables to add to these settings. They can hold the key: keep them inside.
    """
    saved = _read(data)
    added = {}
    url, key = saved.get("url"), saved.get("key")
    # A key only ever goes to the server that it was entered for
    if url and key and not settings.get(KEY):
        if not settings.get(URL):
            added = {URL: f"{url}/api", KEY: key}
        elif _same_server(settings[URL], url):
            added = {KEY: key}
    if "concurrency" in saved and not settings.get(CONCURRENCY):
        added[CONCURRENCY] = str(saved["concurrency"])
    if "tag_platforms" in saved and not settings.get(TAG_PLATFORMS):
        added[TAG_PLATFORMS] = "true" if saved["tag_platforms"] else "false"
    return added


def check_connection(url: str, key: str) -> None:
    """Raise ImmichError unless this is Immich, and the key may do what is needed.

    Args:
        url: Address from normalize_url().
        key: API key.
    """
    # The key is only sent to what seems to be Immich
    version = _get(url, "/server/version")
    if version.status_code != 200 or "major" not in _json_object(version):
        raise ImmichError(f"{url} doesn't seem to be Immich.")

    user = _get(url, "/users/me", key)
    if user.status_code == 401:
        raise ImmichError("Immich didn't accept the key.")
    if user.status_code == 403:
        raise ImmichError("The key lacks the permission user.read.")
    if user.status_code != 200:
        raise ImmichError(f"Immich gave no clear answer (HTTP {user.status_code}).")

    # Any key may read this about itself
    answer = _get(url, "/api-keys/me", key)
    granted = _json_object(answer).get("permissions")
    if answer.status_code != 200 or not isinstance(granted, list):
        raise ImmichError(
            "This version of Immich doesn't say what the key may do. Update Immich, or "
            f"set {URL} and {KEY} in the environment."
        )
    missing = [p for p in PERMISSIONS if p not in granted]
    if missing and "all" not in granted:
        noun = "permission" if len(missing) == 1 else "permissions"
        raise ImmichError(f"The key lacks the {noun} {', '.join(missing)}.")


class ImmichSettings:
    """What the page shows about Immich, and changes."""

    def __init__(self, data: Path, env_file: Path, off: Optional[Any] = None):
        """Prepare the settings.

        Args:
            data: Data folder of the site.
            env_file: File with more variables. It doesn't have to exist.
            off: Why they can't be seen or changed on this site, with a code and message.
        """
        self.off = off
        self._data = data
        self._env_file = env_file
        self._lock = threading.Lock()

    def describe(self) -> Dict[str, Any]:
        """Return the settings that are in use. Only says whether there is a key."""
        outside = self._outside()
        settings = {**outside, **saved_variables(self._data, outside)}
        return {
            "configured": bool(settings.get(URL) and settings.get(KEY)),
            "url": _without_login(settings.get(URL)),
            "concurrency": parse_int_env(
                settings.get(CONCURRENCY) or None, DEFAULT_CONCURRENCY
            ),
            "tag_platforms": parse_bool_env(settings.get(TAG_PLATFORMS) or None, True),
            "from_environment": [
                name
                for name, variable in (
                    ("url", URL),
                    ("key", KEY),
                    ("concurrency", CONCURRENCY),
                    ("tag_platforms", TAG_PLATFORMS),
                )
                if outside.get(variable)
            ],
        }

    def connect(self, url: Optional[str], key: str) -> None:
        """Save the address and key, if they work.

        Always takes both, so that nobody can have a saved key sent to another address.

        Args:
            url: Address of Immich. Not used if the environment has one.
            key: API key.

        Raises:
            ValueError: If one of them can't be right
            ImmichError: If Immich can't be used with them
            SetInEnvironment: If the environment has a key
        """
        outside = self._outside()
        if outside.get(KEY):
            raise SetInEnvironment
        url = normalize_url(outside.get(URL) or url or "")
        key = key.strip()
        if not key:
            raise ValueError("Enter an API key.")
        # Errors about other characters in a header would show the key
        if not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("This isn't an API key of Immich.")
        check_connection(url, key)
        self._save(url=url, key=key)

    def update(self, concurrency: Optional[int], tag_platforms: Optional[bool]) -> None:
        """Change how to upload. None leaves a value as it is.

        Raises:
            SetInEnvironment: If the environment has one of the values
        """
        outside = self._outside()
        if (concurrency is not None and outside.get(CONCURRENCY)) or (
            tag_platforms is not None and outside.get(TAG_PLATFORMS)
        ):
            raise SetInEnvironment
        changes = {"concurrency": concurrency, "tag_platforms": tag_platforms}
        self._save(**{k: v for k, v in changes.items() if v is not None})

    def disconnect(self) -> None:
        """Forget the address and key."""
        self._save(url=None, key=None)

    def clear(self) -> None:
        """Forget everything that was set on the page."""
        with self._lock:
            (self._data / SETTINGS_FILE).unlink(missing_ok=True)

    def _outside(self) -> Dict[str, str]:
        return {**read_dotenv_file(self._env_file), **os.environ}

    def _save(self, **changes: Any) -> None:
        """Change some of the saved values. None removes one."""
        with self._lock:
            values = {**_read(self._data), **changes}
            values = {k: v for k, v in values.items() if v is not None}
            make_private_folder(self._data)
            temporary = self._data / f"{SETTINGS_FILE}.new"
            make_private_file(temporary)
            temporary.write_text(json.dumps(values), encoding="utf-8")
            temporary.replace(self._data / SETTINGS_FILE)  # Never half written


def _read(data: Path) -> Dict[str, Any]:
    path = data / SETTINGS_FILE
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        # Without the error itself, which could quote the file
        logger.warning("Can't read %s (%s)", path, type(e).__name__)
        return {}
    return values if isinstance(values, dict) else {}


def _same_server(url: str, other: str) -> bool:
    try:
        return normalize_url(url) == other
    except ValueError:
        return False


def _without_login(url: Optional[str]) -> Optional[str]:
    """Return an address to show. One from the environment can have a password in it."""
    if not url:
        return None
    try:
        return normalize_url(url)
    except ValueError:
        try:
            return urlsplit(url).hostname
        except ValueError:
            return None


def _get(url: str, path: str, key: Optional[str] = None) -> requests.Response:
    try:
        response = requests.get(
            f"{url}/api{path}",
            headers={"x-api-key": key} if key else {},
            timeout=_TIMEOUT,
            # The key must not go to another address, and uploads can't be redirected
            allow_redirects=False,
        )
    except requests.Timeout:
        raise ImmichError("Immich took too long to answer.") from None
    except (requests.RequestException, ValueError) as e:
        logger.warning("Can't reach Immich (%s)", type(e).__name__)
        raise ImmichError(
            f"Couldn't reach Immich at {url}.{localhost_hint(url)}"
        ) from None
    if response.is_redirect:
        raise ImmichError(f"{url} redirects to another page. Check the address.")
    if response.status_code >= 500:
        raise ImmichError(
            f"Immich isn't working right now (HTTP {response.status_code})."
        )
    return response


def _json_object(response: requests.Response) -> Dict[str, Any]:
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}
