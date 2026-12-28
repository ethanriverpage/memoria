"""
Find the same Instagram message in two exports.

Instagram's exports have no message IDs, and show everyone's current name. So
messages are matched within a conversation: first by time and content, which puts
the few candidates into one bucket, then by who can have sent them. If that is
unclear, messages are not matched, and both are kept.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

import xxhash

from viewer.db.enums import MessageType
from viewer.processors.instagram_ids import DELETED_USER
from viewer.processors.types import FILE_MESSAGE_TYPES

_FILE_TYPES = {t.value for t in FILE_MESSAGE_TYPES}
_REACTION = MessageType.REACTION.value
_UNAVAILABLE = MessageType.UNAVAILABLE_CONTENT.value

# One name can stand for another if at most this share of the messages that
# speak for it would also fit somebody else
_MAX_DOUBT = 0.1
# Contacts are only linked if this many messages agree, and none disagree
_MIN_FOR_CONTACTS = 2


class File:
    """A file of a message. Details of files in an export are read when needed."""

    __slots__ = ("name", "path", "ref", "_missing", "_checksum")

    def __init__(
        self,
        name: str,
        path: Optional[str],
        ref: Any,
        missing: Optional[bool] = None,
        checksum: Optional[str] = None,
    ):
        self.name = name
        self.path = path
        self.ref = ref  # Attachment ID, or the AttachmentRef from the export
        self._missing = missing
        self._checksum = checksum

    @property
    def missing(self) -> bool:
        if self._missing is None:
            self._missing = not (self.path and Path(self.path).exists())
        return self._missing

    @property
    def checksum(self) -> str:
        """Checksum as MediaProcessor makes it, or "" if it is unknown."""
        if self._checksum is None:
            self._checksum = ""
            if not self.missing and self.path:
                with open(self.path, "rb") as file:
                    hasher = xxhash.xxh64()
                    for chunk in iter(lambda: file.read(65536), b""):
                        hasher.update(chunk)
                self._checksum = hasher.hexdigest()
        return self._checksum


@dataclass(eq=False)
class Copy:
    """A message as one export has it, or as the database does."""

    sender: str  # Normalized name, "" if unknown
    mine: bool
    time: str  # ISO 8601 in UTC
    type: str
    text: Optional[str]
    reaction: Optional[str]
    metadata: Dict[str, Any]
    files: Dict[str, File]
    ref: Any  # ID of the row, or the NormalizedMessage
    changed: bool = False
    # A newer name, to use if it turns out to belong to the same contact
    newer_sender: Optional[str] = None

    def bucket(self) -> Tuple:
        """What two copies of a message always have in common."""
        minute = self.time[:16]
        if self.type == _REACTION:
            # Older exports don't say when somebody reacted
            parent = self.metadata.get("parent_timestamp")
            context = self.metadata.get("reaction_context")
            return ("reaction", self.reaction, parent or minute, context)
        if self.text:
            return ("text", minute, self.text)
        if self.type in _FILE_TYPES:
            return ("file", self.time[:19])
        return ("empty", minute)

    def reacted_at(self) -> Optional[str]:
        """Minute of a reaction, or None if the export didn't say."""
        parent = self.metadata.get("parent_timestamp") or ""
        return None if self.time[:16] == parent[:16] else self.time[:16]

    def link(self) -> Optional[str]:
        """ID of a shared post, which stays when the rest of its link changes."""
        url = (self.metadata.get("shared_content") or {}).get("url")
        if not url:
            return None
        parts = [part for part in url.split("?")[0].split("/") if part]
        return parts[-1] if parts else None


# How well two copies fit, best first
_SAME, _OVERLAP, _ONE_HAS_LESS, _NOTHING_TO_COMPARE = range(4)


def _fit(a: Copy, b: Copy) -> Optional[int]:
    """Compare the details of two copies from one bucket. None: they differ."""
    if a.type == _REACTION:
        return _fit_values(a.reacted_at(), b.reacted_at())
    link = _fit_values(a.link(), b.link())
    if link is None:
        return None
    if not a.files or not b.files:
        files = _ONE_HAS_LESS if a.files or b.files else _NOTHING_TO_COMPARE
    elif a.files.keys() == b.files.keys():
        files = _SAME
    elif a.files.keys() & b.files.keys() or _same_content(a, b):
        files = _OVERLAP
    else:
        return None  # Two photos
    if _ONE_HAS_LESS in (link, files):
        return _ONE_HAS_LESS
    return min(link, files)


def _fit_values(a: Optional[str], b: Optional[str]) -> Optional[int]:
    if a == b:
        return _NOTHING_TO_COMPARE if a is None else _SAME
    return _ONE_HAS_LESS if a is None or b is None else None


def _same_content(a: Copy, b: Copy) -> bool:
    checksums = {file.checksum for file in a.files.values()} - {""}
    return any(file.checksum in checksums for file in b.files.values())


@dataclass(frozen=True)
class Roster:
    """The names that one export has in a conversation."""

    names: FrozenSet[str]
    # Sorts exports by age
    key: Tuple[str, str] = ("", "")


def sides(
    senders: Set[str], mine: Set[str], title: Optional[str]
) -> Tuple[Set[str], Set[str]]:
    """
    Tell which names in one export of a direct conversation are who.

    Args:
        senders: Everyone who wrote or reacted
        mine: Those that were recognized as the owner
        title: Name of the other person according to the export

    Returns:
        Names of the owner, and names of the other person
    """
    rest = senders - mine
    if title in mine:
        title = None
    if title in senders:
        rest.discard(title)
        # Not the other person, so the owner under a name we didn't know
        me = rest if not mine and len(rest) == 1 else mine
        return set(me), {title}
    if mine and len(rest) == 1:
        return set(mine), rest
    # Some exports have the same title for every conversation
    if title and not rest and not title.startswith("instagram -"):
        return set(mine), {title}
    return set(mine), set()


def is_other_view(
    me: Set[str], other: Set[str], their_me: Set[str], their_other: Set[str]
) -> bool:
    """
    Whether two exports show a direct conversation from opposite sides.

    That happens if the owner wrote to themselves from another account.
    """
    return bool(me & their_other or other & their_me) and not (
        me & their_me or other & their_other
    )


class People:
    """Which names in a conversation belong to the same person."""

    def __init__(
        self,
        is_group: bool,
        rosters: Iterable[Roster],
        incoming: Roster,
        me: Iterable[str],
        other: Iterable[str] = (),
        contacts: Optional[Dict[str, str]] = None,
        owned: Iterable[str] = (),
        before: Optional["People"] = None,
    ):
        """
        Args:
            is_group: Whether this is a group
            rosters: Names in the exports that were imported before
            incoming: Names in the export that is being imported
            me: Names of the owner in any of them
            other: Names of the other person, in a direct conversation
            contacts: ID of the contact by name
            owned: Names that belong to the "Me" contact
            before: What was learned from other exports of this conversation
        """
        self.is_group = is_group
        self.contacts = contacts or {}
        self.owned = set(owned)
        self.incoming = incoming
        self._stored = list(rosters)
        self._rosters = [*self._stored, incoming]
        # Whoever is on both sides tells nothing
        both = set(me) & set(other)
        self.me = set(me) - both
        self.other = set(other) - both
        self._person: Dict[str, Set[str]] = {}
        self._unsure: Set[str] = set()

        names = set().union(self.me, self.other, *(r.names for r in self._rosters))
        for name in names:
            self._person[name] = {name}
        by_contact = defaultdict(list)
        for name in sorted(names):
            if name in self.contacts:
                by_contact[self.contacts[name]].append(name)
        groups = [sorted(self.me), sorted(self.other), *by_contact.values()]
        if before:
            groups += [sorted(person) for person in before.groups()]
            self._unsure |= before._unsure
        for group in groups:
            for name in group[1:]:
                self._join(group[0], name)

    def person(self, name: str) -> Set[str]:
        """All names of the person with this name."""
        return self._person.setdefault(name, {name})

    def is_me(self, name: str) -> bool:
        return bool(self.person(name) & self.me)

    def is_pool(self, name: str) -> bool:
        """Whether a name stands for everyone in a group without an account."""
        return self.is_group and name.startswith(DELETED_USER)

    def is_sure(self, name: str) -> bool:
        """Whether the names of a person are certain enough to link contacts."""
        return not (self.person(name) & self._unsure)

    def last_used(self, name: str) -> Tuple[str, str]:
        """Newest export with a name."""
        return max((r.key for r in self._rosters if name in r.names), default=("", ""))

    def newest_name(self, names: Iterable[str]) -> str:
        """The current name, preferring real ones to "Instagram User"."""
        return max(
            names,
            key=lambda n: (
                n in self.owned,
                not n.startswith(DELETED_USER),
                self.last_used(n),
                n,
            ),
        )

    def owner(self) -> str:
        """The name to show messages of the owner under, "" if there is none."""
        return self.newest_name(self.me) if self.me else ""

    def is_owner_alias(self, name: str) -> bool:
        """Whether a name is the owner's, but not connected to them elsewhere."""
        if name not in self.me:
            return self.is_me(name)
        return name not in self.owned and self.owner() in self.owned

    def groups(self) -> List[Set[str]]:
        """Everyone who has several names."""
        found = {id(p): p for p in self._person.values() if len(p) > 1}
        return sorted(found.values(), key=min)

    def same(self, stored: str, incoming: str) -> bool:
        """Whether a name in the database and one in the export are one person."""
        if stored == incoming or incoming in self.person(stored):
            return True
        if self.is_pool(incoming):
            # Whoever still has a name in this export has an account
            names = self.person(stored)
            return not names & (self.incoming.names | self.me)
        if self.is_pool(stored):
            names = self.person(incoming)
            return not names & self.me and not any(
                stored in r.names and names & r.names for r in self._stored
            )
        return False

    def learn(self, evidence: Counter) -> None:
        """
        Join people whose names changed.

        Args:
            evidence: Number of messages that fit both names of a pair
        """
        by_name: Dict[str, List[Tuple[int, Tuple[str, str]]]] = defaultdict(list)
        for pair, count in evidence.items():
            if not self._are_two(*pair):
                for name in pair:
                    by_name[name].append((count, pair))
        for (a, b), count in sorted(evidence.items(), key=lambda e: (-e[1], e[0])):
            rivals = [
                other
                for name in (a, b)
                for other, pair in by_name[name]
                if pair != (a, b)
            ]
            if self._are_two(a, b) or max(rivals, default=0) > count * _MAX_DOUBT:
                continue
            certain = count >= _MIN_FOR_CONTACTS and not rivals
            if self._join(a, b) and self.is_group and not certain:
                self._unsure.add(a)

    def representative(self, name: str) -> str:
        """One name for each person, to count evidence by."""
        return min(self.person(name))

    def _are_two(self, a: str, b: str) -> bool:
        """Whether two names are certainly two people."""
        one, two = self.person(a), self.person(b)
        if one is two:
            return False
        if self.is_group:
            # Everyone has one name in an export
            return any(r.names & one and r.names & two for r in self._rosters)
        return bool(
            one & self.me and two & self.other or one & self.other and two & self.me
        )

    def _join(self, a: str, b: str) -> bool:
        one, two = self.person(a), self.person(b)
        if one is two or self.is_pool(a) or self.is_pool(b) or self._are_two(a, b):
            return False
        joined = one | two
        for name in joined:
            self._person[name] = joined
        return True


def match(stored: List[Copy], incoming: List[Copy], people: People) -> Dict[int, int]:
    """
    Find the messages of an export that the database already has.

    Every message is matched at most once, so repeated ones stay apart. Also
    works out which names belong together, see People.

    Returns:
        Position in incoming -> position in stored
    """
    buckets: Dict[Tuple, Tuple[List[int], List[int]]] = {}
    for position, copy in enumerate(incoming):
        buckets.setdefault(copy.bucket(), ([], []))[1].append(position)
    for position, copy in enumerate(stored):
        pair = buckets.get(copy.bucket())
        if pair:
            pair[0].append(position)
    shared = [pair for pair in buckets.values() if pair[0]]

    evidence: Counter = Counter()
    for ours, theirs in shared:
        found = _assign(
            stored, incoming, ours, theirs, lambda a, b: a == b or b in people.person(a)
        )
        old = {
            people.representative(stored[s].sender)
            for s in set(ours) - set(found.values())
            if not people.is_pool(stored[s].sender)
        }
        new = {
            people.representative(incoming[i].sender)
            for i in theirs
            if i not in found and not people.is_pool(incoming[i].sender)
        }
        # Only a message that nobody else can have sent tells something
        if len(old) == 1 and len(new) == 1 and old != new:
            if any(
                _fit(stored[s], incoming[i]) is not None
                for s in ours
                for i in theirs
                if i not in found and s not in found.values()
            ):
                evidence[(old.pop(), new.pop())] += 1
    people.learn(evidence)

    matches: Dict[int, int] = {}
    for ours, theirs in shared:
        found = _assign(stored, incoming, ours, theirs, people.same)
        found.update(_changed_links(stored, incoming, ours, theirs, found, people))
        matches.update(found)
    return matches


def _changed_links(
    stored: List[Copy],
    incoming: List[Copy],
    ours: List[int],
    theirs: List[int],
    found: Dict[int, int],
    people: People,
) -> Dict[int, int]:
    """
    Pair shared posts whose link is another one in a newer export.

    Only if each side has just one left from that second and person. Two posts
    that were really shared at once are in both exports, and each has its pair.
    """
    used = set(found.values())
    left = [s for s in ours if s not in used and stored[s].link()]
    new = [i for i in theirs if i not in found and incoming[i].link()]

    def fits(s: int, i: int) -> bool:
        a, b = stored[s], incoming[i]
        return (
            a.time[:19] == b.time[:19]
            and people.same(a.sender, b.sender)
            and not (a.files and b.files)
        )

    pairs = {}
    for i in new:
        candidates = [s for s in left if fits(s, i)]
        if len(candidates) == 1 and sum(fits(candidates[0], n) for n in new) == 1:
            pairs[i] = candidates[0]
    return pairs


def _assign(
    stored: List[Copy], incoming: List[Copy], ours: List[int], theirs: List[int], same
) -> Dict[int, int]:
    """
    Pair the messages of one bucket, best fits first.

    Messages where one side has less come before those with nothing to compare.
    So a photo fills the place of a copy without it, whatever came first.
    """
    pairs = []
    for i in theirs:
        for s in ours:
            a, b = stored[s], incoming[i]
            if same(a.sender, b.sender):
                fit = _fit(a, b)
                if fit is not None:
                    pairs.append((fit, a.sender != b.sender, i, s))
    pairs.sort()
    found: Dict[int, int] = {}
    used: Set[int] = set()
    for _, _, i, s in pairs:
        if i not in found and s not in used:
            found[i] = s
            used.add(s)
    return found


@dataclass
class Gain:
    """Files that a copy in the database takes over from another one."""

    added: List[File] = field(default_factory=list)
    # The database has the name, but not the file
    found: List[Tuple[File, File]] = field(default_factory=list)


def combine(stored: Copy, other: Copy, people: People) -> Gain:
    """Add to a copy what another copy of the same message has in addition."""
    gain = Gain()
    if other.mine and not stored.mine:
        stored.mine = stored.changed = True
    sender = _better_sender(stored, other, people)
    if sender != stored.sender:
        stored.sender, stored.changed = sender, True
        name = other.metadata.get("sender_display_name")
        if name:
            stored.metadata["sender_display_name"] = name

    if stored.type == _REACTION:
        if stored.reacted_at() is None and other.reacted_at():
            stored.time, stored.changed = other.time, True
        return gain

    checksums = {f.checksum for f in stored.files.values()} if stored.files else set()
    had_files = bool(stored.files)
    for name, file in other.files.items():
        ours = stored.files.get(name)
        if ours is None:
            if not had_files or not file.checksum or file.checksum not in checksums:
                gain.added.append(file)
                stored.files[name] = file
        elif ours.missing and not file.missing:
            gain.found.append((ours, file))
            stored.files[name] = file
    if gain.added and not had_files and stored.type != other.type:
        stored.type, stored.changed = other.type, True
    if stored.type == _UNAVAILABLE and other.type != _UNAVAILABLE:
        # The newer export no longer has what was shared
        stored.type, stored.changed = other.type, True
        stored.metadata.pop("unavailable_type", None)

    _combine_metadata(stored, other, people)
    return gain


def _better_sender(stored: Copy, other: Copy, people: People) -> str:
    """Choose between two names of a sender, whichever export came first."""
    a, b = stored.sender, other.sender
    if a == b or not b:
        return a
    if people.is_me(a) or people.is_me(b):
        # An alias of the owner can only be recognized here
        names = [name for name in (a, b) if not people.is_owner_alias(name)]
        return people.newest_name(names or [people.owner()])
    if not a or a.startswith(DELETED_USER) != b.startswith(DELETED_USER):
        return b if not a or a.startswith(DELETED_USER) else a
    if people.last_used(b) <= people.last_used(a):
        return a
    # Contacts that are apart stay apart: the user may have split them
    contacts = people.contacts
    if a in contacts and b in contacts and contacts[a] != contacts[b]:
        stored.newer_sender = b
        return a
    return b


def _combine_metadata(stored: Copy, other: Copy, people: People) -> None:
    ours, theirs = stored.metadata, other.metadata

    def details(shared: Optional[dict]) -> int:
        return sum(1 for value in (shared or {}).values() if value)

    if details(theirs.get("shared_content")) > details(ours.get("shared_content")):
        ours["shared_content"] = theirs["shared_content"]
        stored.changed = True
    known = theirs.get("unavailable_type")
    if ours.get("unavailable_type") == "unknown" and known not in (None, "unknown"):
        ours["unavailable_type"] = known
        stored.changed = True

    # The page shows the reactions that are listed here
    reactions = list(ours.get("inline_reactions") or [])
    for reaction in theirs.get("inline_reactions") or []:
        same = next(
            (
                r
                for r in reactions
                if r.get("emoji") == reaction.get("emoji")
                and people.same(r.get("reactor") or "", reaction.get("reactor") or "")
            ),
            None,
        )
        if same is None:
            reactions.append(reaction)
        elif (same.get("reactor") or "").startswith(DELETED_USER) and same != reaction:
            reactions[reactions.index(same)] = {**same, "reactor": reaction["reactor"]}
    if reactions != (ours.get("inline_reactions") or []):
        ours["inline_reactions"] = reactions
        stored.changed = True
