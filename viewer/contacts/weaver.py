"""Contacts from Weaver, the self-hosted contact hub.

One way: names, phones, emails and photos are read from Weaver, and nothing is ever
sent to it. A token with the `read` scope is enough.
"""

import json
import logging
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit

import requests

from viewer.db import get_connection, get_transaction
from viewer.exceptions import MessagesArchiveException
from .matcher import ContactMatcher, SuggestedMatchCandidate
from .merger import MERGE_TYPE_AUTO_WEAVER, TRIGGERED_BY_IMPORT, ContactMerger
from .vcard_importer import VCardImporter

logger = logging.getLogger(__name__)

TOKEN_PATH = "/api/v1/token"
EXPORT_PATH = "/export/vcard"
TIMEOUT = (5, 60)  # Seconds to connect, and between bytes: an export with photos is large

SETTINGS_KEY = "weaver"

SAME_CARD_CONFIDENCE = 0.95
SAME_CARD_REASON = "Same person in Weaver"


class WeaverError(MessagesArchiveException):
    """Weaver could not be read. The message is meant for the user."""


@dataclass(frozen=True)
class WeaverConnection:
    """Where Weaver is, the API token for it, and when contacts were last read."""

    url: str
    token: str
    last_synced_at: Optional[str] = None


class WeaverConnectionStore:
    """Keeps the connection in the settings of the database."""

    def load(self) -> Optional[WeaverConnection]:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,)
            ).fetchone()
        return WeaverConnection(**json.loads(row["value"])) if row else None

    def save(self, connection: WeaverConnection) -> None:
        with get_transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (SETTINGS_KEY, json.dumps(asdict(connection))),
            )

    def mark_synced(self, connection: WeaverConnection) -> None:
        """Remember that contacts were read now."""
        now = datetime.now(timezone.utc).isoformat()
        self.save(replace(connection, last_synced_at=now))

    def delete(self) -> None:
        with get_transaction() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (SETTINGS_KEY,))


class WeaverClient:
    """Reads from Weaver's API."""

    def __init__(self, connection: WeaverConnection):
        self.connection = connection

    def check(self) -> None:
        """Raise WeaverError unless this is Weaver and the token can read contacts."""
        self._get(TOKEN_PATH, "application/json")

    def export_vcards(self) -> str:
        """All active contacts, as one vCard file."""
        response = self._get(EXPORT_PATH, "text/vcard")
        return response.content.decode("utf-8", errors="replace")

    def _get(self, path: str, content_type: str) -> requests.Response:
        url = self.connection.url
        try:
            response = requests.get(
                url + path,
                headers={"Authorization": f"Bearer {self.connection.token}"},
                timeout=TIMEOUT,
                # A redirect is a sign-in page or a wrong address, and must not get the token
                allow_redirects=False,
            )
        except requests.Timeout as e:
            raise WeaverError("Weaver took too long to answer.") from e
        except (requests.RequestException, ValueError) as e:
            logger.warning("Weaver request failed: %s", e)
            raise WeaverError(f"Couldn't reach Weaver at {url}.{_localhost_hint(url)}") from e

        if response.status_code == 401:
            raise WeaverError("Weaver didn't accept the token. It may be expired or revoked.")
        if response.status_code == 403:
            raise WeaverError("The Weaver token needs the read scope.")
        if response.is_redirect:
            raise WeaverError(f"{url} redirects to another page. Check the address.")
        if response.status_code >= 500:
            raise WeaverError(f"Weaver isn't working right now (HTTP {response.status_code}).")
        if (
            response.status_code != 200
            or not response.headers.get("Content-Type", "").startswith(content_type)
        ):
            raise WeaverError(f"{url} doesn't seem to be Weaver.")
        return response


def _localhost_hint(url: str) -> str:
    """In Docker, localhost is the container rather than the computer."""
    if urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1"):
        return ""
    return " If Memoria runs in Docker, use host.docker.internal instead of localhost."


def normalize_url(url: str) -> str:
    """The base address of Weaver from what the user entered. Raises ValueError."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    url = url.rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter an address like https://weaver.example.com.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Enter only the address, without a password or anything after it.")
    return url.removesuffix("/console")


def import_vcards(content: str) -> dict:
    """
    Import the contacts of a Weaver export.

    Weaver decides who is one person: contacts here that are on the same card are
    merged, unless the user said that they are not the same.

    A contact that is on several cards, such as a landline that people share, is only
    suggested as a duplicate. Merging it would join the people on those cards.

    Returns:
        The stats of the vCard import, with `contacts_merged` and `matches_suggested`
    """
    stats = VCardImporter().import_text(content)
    cards = stats.pop("card_contacts")
    # A card that failed is still in Weaver, so then only add to what is known
    _mark_identities(stats.pop("card_identities"), replace_all=not stats["errors"])
    card_counts = Counter(contact_id for card in cards for contact_id in card)
    separate = _load_rejected_pairs()
    me = _get_me()

    stats["contacts_merged"] = 0
    suggestions = []
    for card in cards:
        own = [contact_id for contact_id in card if card_counts[contact_id] == 1]
        # Start with "Me", which can't be merged into anyone else
        own.sort(key=lambda contact_id: contact_id != me)
        merged = own[:1]
        undecided = [contact_id for contact_id in card if card_counts[contact_id] > 1]
        for contact_id in own[1:]:
            if any(frozenset((contact_id, other)) in separate for other in merged):
                continue
            if _merge(contact_id, merged[0]):
                merged.append(contact_id)
                stats["contacts_merged"] += 1
            else:
                undecided.append(contact_id)

        first, *others = [*merged[:1], *undecided]
        suggestions += [
            SuggestedMatchCandidate(first, other, SAME_CARD_CONFIDENCE, SAME_CARD_REASON)
            for other in others
        ]
    stats["matches_suggested"] = ContactMatcher().save_suggestions(suggestions)
    return stats


def _mark_identities(identities: set[tuple[str, str]], replace_all: bool) -> None:
    """Remember which phones and emails, given as (type, value), are in Weaver."""
    with get_transaction() as conn:
        if replace_all:
            conn.execute("UPDATE contact_identities SET in_weaver = 0 WHERE in_weaver = 1")
        conn.executemany(
            """UPDATE contact_identities SET in_weaver = 1
               WHERE identity_type = ? AND identity_value = ?""",
            identities,
        )


def _merge(source_id: str, target_id: str) -> bool:
    try:
        ContactMerger().merge(
            source_id,
            target_id,
            merge_type=MERGE_TYPE_AUTO_WEAVER,
            reason=SAME_CARD_REASON,
            triggered_by=TRIGGERED_BY_IMPORT,
        )
    except Exception:
        logger.exception("Couldn't merge two contacts of a Weaver card")
        return False
    return True


def _load_rejected_pairs() -> set[frozenset[str]]:
    """Contacts that the user said are not the same, or split apart."""
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT contact_a_id, contact_b_id FROM suggested_matches
               WHERE status = 'rejected'"""
        )
        return {frozenset((row["contact_a_id"], row["contact_b_id"])) for row in rows}


def _get_me() -> Optional[str]:
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM contacts WHERE is_me = 1").fetchone()
        return row["id"] if row else None
