"""Find out which contact of the viewer a caption means."""

import re
import unicodedata
from collections import defaultdict
from typing import Dict, List, NamedTuple, Optional, Set

from common.upload.caption_store import Identity
from viewer.captions.text import Person
from viewer.contacts.display_name import DisplayNameResolver
from viewer.contacts.normalizer import get_normalizer
from viewer.db import get_connection
from viewer.db.enums import IdentityType, Platform

# Google Voice and Discord are not in the viewer. Phone numbers are still found
_PLATFORMS = {
    ("iMessage", ""): Platform.IMESSAGE,
    ("Google", "chat"): Platform.GOOGLE_CHAT,
    ("Instagram", "messages"): Platform.INSTAGRAM,
    ("Snapchat", "messages"): Platform.SNAPCHAT,
}
# What exports write if they don't say who it was
_NOBODY = {"me", "unknown", "instagram user", "deleted user"}
_USERNAMES_ONLY = (Platform.INSTAGRAM, Platform.SNAPCHAT)
# How exports list the people in a group without a name
_BETWEEN_PEOPLE = re.compile(r"(?<!\\), | & ")


class Match(NamedTuple):
    """A contact for someone in a caption."""

    name: Optional[str]  # None if the contact has no name, or is the user
    link: Optional[Identity] = None  # To remember, if only the name matched


class Ambiguous(Exception):
    """Several contacts could be meant."""


class NotFound(Exception):
    """No contact matches."""


class Directory:
    """The contacts of the viewer, as they are when this is created."""

    def __init__(self) -> None:
        self._contacts: Dict[Identity, str] = {}
        self._by_value: Dict[tuple, Set[str]] = defaultdict(set)
        self._by_name: Dict[tuple, Set[str]] = defaultdict(set)
        self._identities: Dict[tuple, List[Identity]] = defaultdict(list)
        self._anywhere: Dict[str, Set[str]] = defaultdict(set)
        self._loosely: Dict[str, Set[str]] = defaultdict(set)
        self._names: Dict[str, Optional[str]] = {}
        self._normalizer = get_normalizer()
        with get_connection() as conn:
            contacts = {
                row["id"]: row
                for row in conn.execute("SELECT id, display_name, is_me FROM contacts")
            }
            identities = conn.execute(
                """SELECT contact_id, platform, identity_type, identity_value, display_name
                   FROM contact_identities"""
            ).fetchall()
            self._groups = {
                (row["platform"], self._comparable(row["name"]))
                for row in conn.execute(
                    "SELECT platform, name FROM conversations WHERE is_group AND name <> ''"
                )
            }
        self._group_names = {name for _, name in self._groups}
        named = {id for id, row in contacts.items() if row["display_name"]}
        for row in identities:
            contact, platform = row["contact_id"], row["platform"]
            identity = Identity(platform, row["identity_type"], row["identity_value"])
            self._contacts[identity] = contact
            self._by_value[identity.type, identity.value].add(contact)
            self._identities[contact, platform].append(identity)
            self._identities[contact, ""].append(identity)  # Of any platform
            if row["display_name"]:
                named.add(contact)
            for name in (row["display_name"], contacts[contact]["display_name"]):
                if name:
                    self._by_name[platform, self._comparable(name)].add(contact)
                    self._add_name(name, contact)
        resolver = DisplayNameResolver()
        for id, row in contacts.items():
            if row["display_name"]:
                self._add_name(row["display_name"], id)
            # Without a name, the resolver would return a number again
            usable = id in named and not row["is_me"]
            self._names[id] = resolver.resolve(id) if usable else None

    def _add_name(self, name: str, contact: str) -> None:
        self._anywhere[self._comparable(name)].add(contact)
        self._loosely[self._loose(name)].add(contact)

    def _loose(self, name: str) -> str:
        """Return a full name without punctuation, or "" if it could be a username."""
        kept = "".join(c for c in name if unicodedata.category(c)[0] != "P")
        comparable = self._comparable(kept)
        return comparable if " " in comparable else ""

    def _comparable(self, name: Optional[str]) -> str:
        return self._normalizer.normalize_for_comparison(name or "")

    def follow(self, link: Identity) -> Optional[Match]:
        """Return the contact that an identity belongs to now."""
        contact = self._contacts.get(link)
        return Match(self._names[contact], link) if contact else None

    def find(self, person: Person, by_name: bool = False) -> Optional[Match]:
        """Return the contact for someone in a caption, or None to leave them as is.

        Args:
            person: Who to look for.
            by_name: Also accept a contact that only has the same name.

        Raises:
            Ambiguous: If several contacts match, or only the name does.
            NotFound: If no contact matches. Names that may be of a group don't count.
        """
        comparable = self._comparable(person.text)
        if not comparable or comparable in _NOBODY:
            return None
        if self._lists_people(person.text):
            return None
        platform = _PLATFORMS.get((person.platform, person.service))
        value, type = self._normalizer.normalize(
            person.text,
            IdentityType.USERNAME if platform in _USERNAMES_ONLY else None,
        )
        if platform:
            contact = self._contacts.get(Identity(platform.value, type.value, value))
            if contact and not self._may_be_group(person, platform, type):
                return Match(self._names[contact])
        if type != IdentityType.USERNAME:
            contacts = self._by_value.get((type.value, value), set())
            if contacts:
                return Match(self._names[_only(contacts)])
            raise NotFound

        if platform and self._may_be_group(person, platform, type):
            return None
        contacts = platform and self._by_name.get((platform.value, comparable))
        if not contacts:
            # Some exports don't say that a chat is a group, so it looks like a person
            if person.is_title or comparable in self._group_names:
                return None
            # The person may only be known from another platform or an address book
            contacts = self._anywhere.get(comparable)
            if not contacts and (loose := self._loose(person.text)):
                contacts = self._loosely.get(loose)
            if not contacts:
                raise NotFound
            platform = None
        contact = _only(contacts)
        if not by_name:
            if self._comparable(self._names[contact]) in ("", comparable):
                return None  # Nothing to replace
            raise Ambiguous
        identities = self._identities[contact, platform.value if platform else ""]
        # With two numbers there is no telling which one it was
        link = identities[0] if len(identities) == 1 else None
        return Match(self._names[contact], link)

    def _lists_people(self, text: str) -> bool:
        """Say whether this is a group without a name, such as "Ann Lee, Bo Diaz"."""
        parts = _BETWEEN_PEOPLE.split(text)
        if len(parts) < 2 or self._comparable(text) in self._anywhere:
            return False
        # "Lee, Jr" and "Diaz, Bo" are one person
        return all(
            " " in part.strip()
            or self._comparable(part) in self._anywhere
            or self._normalizer.normalize(part)[1] != IdentityType.USERNAME
            for part in parts
        )

    def _may_be_group(self, person: Person, platform: Platform, type: IdentityType) -> bool:
        """Say whether a title could be the name of a group instead of a person."""
        if not person.is_title or type != IdentityType.USERNAME:
            return False
        # Only Instagram names a chat with one person after them without "DM with"
        return (
            platform != Platform.INSTAGRAM
            or (platform.value, self._comparable(person.text)) in self._groups
        )


def _only(contacts: Set[str]) -> str:
    if len(contacts) > 1:
        raise Ambiguous
    return next(iter(contacts))
