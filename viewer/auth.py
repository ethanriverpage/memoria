"""One password for the web interface, with signed session cookies.

The password file holds a salted scrypt hash and the key that signs sessions.
Setting a new password replaces both, which signs out every browser.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from viewer.private import make_private_folder

COOKIE = "memoria_session"
SESSION_SECONDS = 30 * 24 * 3600
MIN_PASSWORD_LENGTH = 8

# Failed sign-ins allowed within the window, for everyone together: behind a
# reverse proxy all requests come from the same address
MAX_FAILURES = 10
FAILURE_WINDOW_SECONDS = 300

_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 2**26}


class TooManyAttempts(Exception):
    """Raised when sign-in is paused after too many wrong passwords."""


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)


def set_password(path: Path, password: str) -> None:
    """Store a new password. Raises ValueError if it is too short."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Use at least {MIN_PASSWORD_LENGTH} characters")
    salt = secrets.token_bytes(16)
    data = {
        "salt": salt.hex(),
        "hash": _hash(password, salt).hex(),
        "session_key": secrets.token_hex(32),
    }
    make_private_folder(path.parent)
    temporary = path.with_name(path.name + ".new")
    temporary.unlink(missing_ok=True)
    # Never readable by others, not even for a moment
    with os.fdopen(
        os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as f:
        json.dump(data, f)
    temporary.replace(path)


class Authenticator:
    """Checks passwords and sessions against a password file."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        data = json.loads(path.read_text())
        self._salt = bytes.fromhex(data["salt"])
        self._password_hash = bytes.fromhex(data["hash"])
        self._key = bytes.fromhex(data["session_key"])
        self._clock = clock
        self._failures: list[float] = []
        self._lock = threading.Lock()

    def sign_in(self, password: str) -> Optional[str]:
        """Return a session token, or None if the password is wrong."""
        # One at a time, so that parallel guesses can't slip past the limit
        with self._lock:
            now = self._clock()
            self._failures = [
                t for t in self._failures if now - t < FAILURE_WINDOW_SECONDS
            ]
            if len(self._failures) >= MAX_FAILURES:
                raise TooManyAttempts
            if not hmac.compare_digest(
                _hash(password, self._salt), self._password_hash
            ):
                self._failures.append(now)
                return None
            self._failures.clear()
        return self.new_session()

    def new_session(self, seconds: int = SESSION_SECONDS) -> str:
        """Return a session token without asking for the password.

        Only for who can read the password file, and so everything else in its folder.
        """
        expires = str(int(self._clock()) + seconds)
        return f"{expires}.{self._sign(expires)}"

    def is_valid(self, token: Optional[str]) -> bool:
        """Whether a session token is genuine and has not expired."""
        expires, _, signature = (token or "").partition(".")
        if not hmac.compare_digest(signature.encode(), self._sign(expires).encode()):
            return False
        return int(expires) > self._clock()

    def _sign(self, value: str) -> str:
        digest = hmac.new(self._key, value.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode().rstrip("=")
