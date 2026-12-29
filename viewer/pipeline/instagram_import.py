"""Import Instagram conversations, continuing the ones that are already there."""

import json
import logging
import sqlite3
from dataclasses import dataclass, replace
from datetime import timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple, Union
from uuid import uuid4

from viewer.contacts.instagram_names import NameLinker
from viewer.db import get_connection, get_transaction
from viewer.db.enums import Platform
from viewer.processors.instagram import InstagramProcessor
from viewer.processors.instagram_ids import DELETED_USER
from viewer.processors.instagram_ids import conversation_id as id_of_folder
from viewer.processors.types import (
    INSTAGRAM_ID_PREFIX,
    NormalizedConversation,
    NormalizedMessage,
)

from .deduplication import DeduplicationEngine
from .identity_resolver import IdentityResolver
from .instagram_matching import (
    Copy,
    File,
    Gain,
    People,
    Roster,
    combine,
    is_other_view,
    match,
    sides,
)
from .media_processor import MediaProcessor
from .message_writer import MessageWriter

logger = logging.getLogger(__name__)

INSTAGRAM = Platform.INSTAGRAM.value

OLD_DATABASE = (
    "This database has Instagram messages from an older version, which would be "
    "added again. Import all exports again, and delete the existing messages first"
)

# Added to the ID of a conversation between two accounts of the owner, for the
# view from the second one
OTHER_VIEW = ":2"


def has_old_messages(conn: sqlite3.Connection) -> bool:
    """Whether Instagram messages have IDs that this version can't continue."""
    folders = conn.execute(
        "SELECT platform_id FROM conversations WHERE platform = ?", (INSTAGRAM,)
    )
    if any(row[0] and id_of_folder(row[0]) != row[0] for row in folders):
        return True
    return bool(
        conn.execute(
            """SELECT EXISTS (
                   SELECT 1 FROM messages
                   WHERE platform = ? AND SUBSTR(id, 1, ?) != ?
               )""",
            (INSTAGRAM, len(INSTAGRAM_ID_PREFIX), INSTAGRAM_ID_PREFIX),
        ).fetchone()[0]
    )


def by_conversation(
    records: Iterable[Union[NormalizedConversation, NormalizedMessage]],
) -> Iterator[Tuple[NormalizedConversation, List[NormalizedMessage]]]:
    """Group what the processor yields: each conversation comes before its messages."""
    conversation: Optional[NormalizedConversation] = None
    messages: List[NormalizedMessage] = []
    for record in records:
        if isinstance(record, NormalizedConversation):
            if conversation:
                yield conversation, messages
            conversation, messages = record, []
        else:
            messages.append(record)
    if conversation:
        yield conversation, messages


def load_copies(conn: sqlite3.Connection, conversation_id: str) -> List[Copy]:
    """Read the messages of a conversation from the database."""
    files: Dict[str, Dict[str, File]] = {}
    for row in conn.execute(
        """SELECT a.id, a.message_id, a.original_filename, a.source_path,
                  a.is_missing, a.checksum
           FROM messages m JOIN attachments a ON a.message_id = m.id
           WHERE m.conversation_id = ? ORDER BY a.rowid""",
        (conversation_id,),
    ):
        name = row["original_filename"] or ""
        files.setdefault(row["message_id"], {})[name] = File(
            name,
            row["source_path"],
            row["id"],
            missing=bool(row["is_missing"]),
            checksum=row["checksum"] or "",
        )
    return [
        Copy(
            sender=row["identity_value"] or "",
            mine=bool(row["is_from_me"]),
            time=row["timestamp"],
            type=row["message_type"],
            text=row["text"],
            reaction=row["reaction_type"],
            metadata=json.loads(row["raw_metadata"]) if row["raw_metadata"] else {},
            files=files.get(row["id"], {}),
            ref=row["id"],
        )
        for row in conn.execute(
            """SELECT m.id, i.identity_value, m.is_from_me, m.timestamp,
                      m.message_type, m.text, m.reaction_type, m.raw_metadata
               FROM messages m
               LEFT JOIN contact_identities i ON i.id = m.sender_identity_id
               WHERE m.conversation_id = ? ORDER BY m.rowid""",
            (conversation_id,),
        )
    ]


def claim_for_owner(copies: Iterable[Copy], people: People) -> None:
    """Mark what the owner sent, also under a name that wasn't recognized."""
    for copy in copies:
        if people.is_me(copy.sender):
            if not copy.mine:
                copy.mine = copy.changed = True
            if people.is_owner_alias(copy.sender):
                copy.sender, copy.changed = people.owner(), True


def tidy_participants(
    conn: sqlite3.Connection,
    conversation_id: str,
    people: People,
    identities: Dict[str, str],
) -> None:
    """Remove names from a conversation that are only an older name of somebody."""
    writing = {
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT sender_identity_id FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        )
    }
    old: Set[str] = set()
    for names in people.groups():
        known = [name for name in names if name in identities]
        if len(known) > 1:
            old |= set(known) - {people.newest_name(known)}
    conn.executemany(
        """DELETE FROM conversation_participants
           WHERE conversation_id = ? AND identity_id = ?""",
        [
            (conversation_id, identities[name])
            for name in old
            if identities[name] not in writing
        ],
    )


@dataclass
class _Known:
    """What the database has about a conversation."""

    id: Optional[str]
    platform_id: str
    is_group: bool
    copies: List[Copy]
    rosters: List[Roster]
    me: Set[str]
    other: Set[str]


class InstagramImporter:
    """
    Writes the conversations of one export.

    Unlike other platforms, Instagram has no IDs to look up. So whole
    conversations are compared, see instagram_matching.py.
    """

    def __init__(
        self,
        resolver: IdentityResolver,
        media: MediaProcessor,
        writer: MessageWriter,
        dedup: DeduplicationEngine,
        processor: InstagramProcessor,
        export_id: str,
        path: Path,
    ):
        self._resolver = resolver
        self._media = media
        self._writer = writer
        self._dedup = dedup
        self._export_id = export_id
        self._ids_in_export = processor.conversation_ids(path)
        self._key = (processor.exported_at(path), path.name)
        self._linker = NameLinker()
        # Conversations that already have the names of this export
        self._named: Set[str] = set()
        self._aliases: Dict[str, List[str]] = {}
        with get_transaction() as conn:
            conn.execute(
                "UPDATE exports SET exported_at = ? WHERE id = ?",
                (self._key[0], export_id),
            )

    def write(
        self, conversation: NormalizedConversation, messages: List[NormalizedMessage]
    ) -> Tuple[int, int, int]:
        """
        Write what is new in a conversation.

        Returns:
            Number of messages that were added, skipped and could not be written
        """
        incoming = [self._copy(message) for message in messages]
        mine = {copy.sender for copy in incoming if copy.mine}
        named = {self._name(n) for n in conversation.participant_identifiers if n}
        senders = {copy.sender for copy in incoming if copy.sender}
        if conversation.is_group:
            me, other = mine, set()
        else:
            me, other = sides(senders, mine, next(iter(named), None))

        known = self._find(conversation, me, other)
        is_group = known.is_group or conversation.is_group
        roster = Roster(frozenset(senders | named), self._key)
        names = roster.names.union(
            known.me, known.other, *(r.names for r in known.rosters)
        )
        identities, contacts, owned = self._look_up(names)
        people = People(
            is_group,
            known.rosters,
            roster,
            me=known.me | me,
            other=set() if is_group else known.other | other,
            contacts=contacts,
            owned=owned,
        )
        matches = match(known.copies, incoming, people)

        # The owner under a name that this export didn't connect to them
        claim_for_owner(incoming, people)

        conversation = replace(conversation, platform_id=known.platform_id)
        known.id = self._writer.ensure_conversation(conversation, self._export_id)
        identities = self._identify(conversation, incoming, roster, people, identities)

        gains: List[Tuple[Copy, Gain]] = []
        for position, other_position in matches.items():
            stored = known.copies[other_position]
            gain = combine(stored, incoming[position], people)
            if gain.added or gain.found:
                gains.append((stored, gain))
        claim_for_owner(known.copies, people)

        added = failed = 0
        with get_transaction() as conn:
            self._save(conn, known, gains, identities)
            self._save_names(
                conn, known.id, conversation, known, roster, people, identities
            )
            used = {copy.ref for copy in known.copies}
            for position, copy in enumerate(incoming):
                if position in matches or self._is_from_other_account(
                    conn, copy, known.id, is_group
                ):
                    continue
                try:
                    self._add(
                        copy, conversation.platform_id, identities, used, is_group
                    )
                    added += 1
                except Exception as e:
                    logger.warning(f"Failed to process message: {e}")
                    failed += 1
            refused = len(self._writer.commit())
            tidy_participants(conn, known.id, people, identities)
        self._linker.add(people, identities)
        for copy in known.copies:
            if copy.newer_sender and copy.sender in identities:
                self._linker.rename_sender(
                    copy.ref, identities[copy.sender], identities[copy.newer_sender]
                )
        added, failed = added - refused, failed + refused
        return added, len(messages) - added - failed, failed

    def finish(self) -> None:
        """Link the contacts of people whose names changed."""
        self._linker.link()

    # Reading

    def _name(self, name: Optional[str]) -> str:
        """Normalize a name as contact_identities has it."""
        return self._resolver.normalize(Platform.INSTAGRAM, name) if name else ""

    def _copy(self, message: NormalizedMessage) -> Copy:
        timestamp = message.timestamp.astimezone(timezone.utc)
        # Numbers from the processor only count within this export
        message.raw_metadata.pop("occurrence", None)
        return Copy(
            sender=self._name(message.sender_identifier),
            mine=message.is_from_me,
            time=timestamp.isoformat(),
            type=message.message_type.value,
            text=message.text,
            reaction=message.reaction_type,
            metadata=message.raw_metadata,
            files={
                a.original_filename: File(a.original_filename, str(a.source_path), a)
                for a in message.attachments
            },
            ref=message,
        )

    def _find(
        self, conversation: NormalizedConversation, me: Set[str], other: Set[str]
    ) -> _Known:
        """Read the conversation that an export continues, if there is one."""
        views = (conversation.platform_id, conversation.platform_id + OTHER_VIEW)
        for platform_id in views:
            known = self._read(platform_id)
            if known.id is None or known.is_group or conversation.is_group:
                return known
            if not is_other_view(known.me, known.other, me, other):
                return known
        return known

    def _read(self, platform_id: str) -> _Known:
        with get_connection() as conn:
            row = conn.execute(
                """SELECT id, is_group FROM conversations
                   WHERE platform = ? AND platform_id = ?""",
                (INSTAGRAM, platform_id),
            ).fetchone()
            if row is None:
                return _Known(None, platform_id, False, [], [], set(), set())
            copies = load_copies(conn, row["id"])
            rosters: Dict[Tuple[str, str], Set[str]] = {}
            me = {copy.sender for copy in copies if copy.mine and copy.sender}
            other: Set[str] = set()
            for name in conn.execute(
                """SELECT i.identity_value AS name, n.role, n.export_id,
                          COALESCE(e.exported_at, '') AS made, e.path
                   FROM conversation_names n
                   JOIN contact_identities i ON i.id = n.identity_id
                   JOIN exports e ON e.id = n.export_id
                   WHERE n.conversation_id = ?""",
                (row["id"],),
            ):
                # Reading an export again must not make its names look like two people
                if name["export_id"] != self._export_id:
                    rosters.setdefault((name["made"], name["path"]), set()).add(
                        name["name"]
                    )
                if name["role"] == "me":
                    me.add(name["name"])
                elif name["role"] == "other":
                    other.add(name["name"])
        return _Known(
            row["id"],
            platform_id,
            bool(row["is_group"]),
            copies,
            [Roster(frozenset(names), key) for key, names in rosters.items()],
            me,
            other,
        )

    def _look_up(
        self, names: Iterable[str]
    ) -> Tuple[Dict[str, str], Dict[str, str], Set[str]]:
        """Return the identities and contacts of names, and which are the owner's."""
        identities, contacts, owned = {}, {}, set()
        with get_connection() as conn:
            for name in names:
                row = conn.execute(
                    """SELECT i.id, i.contact_id, c.is_me
                       FROM contact_identities i JOIN contacts c ON c.id = i.contact_id
                       WHERE i.platform = ? AND i.identity_type = 'username'
                       AND i.identity_value = ?""",
                    (INSTAGRAM, name),
                ).fetchone()
                if row:
                    identities[name], contacts[name] = row["id"], row["contact_id"]
                if (
                    self._resolver.is_me(Platform.INSTAGRAM, name)
                    or row
                    and row["is_me"]
                ):
                    owned.add(name)
        return identities, contacts, owned

    # Writing

    def _identify(
        self,
        conversation: NormalizedConversation,
        incoming: List[Copy],
        roster: Roster,
        people: People,
        identities: Dict[str, str],
    ) -> Dict[str, str]:
        """Make sure that every name in the export has an identity."""
        shown = {
            self._name(name): shown
            for name, shown in conversation.participant_display_names.items()
        }
        for copy in incoming:
            name = copy.metadata.get("sender_display_name")
            if name and copy.sender not in shown:
                shown[copy.sender] = name
        identities = dict(identities)
        for name in sorted(roster.names):
            if people.is_owner_alias(name) and name not in identities:
                continue
            # A new name of somebody who already has a contact
            known = [
                n
                for n in people.person(name)
                if n in people.contacts and n not in people.me
            ]
            contact = None
            if known and people.is_sure(name):
                contact = people.contacts[people.newest_name(known)]
            identities[name] = self._resolver.resolve(
                Platform.INSTAGRAM,
                name,
                shown.get(name)
                or ("Deleted User" if name.startswith(DELETED_USER) else None),
                contact_id=contact,
            )
        return identities

    def _save(
        self,
        conn: sqlite3.Connection,
        known: _Known,
        gains: List[Tuple[Copy, Gain]],
        identities: Dict[str, str],
    ) -> None:
        """Update messages that were already there."""
        conn.executemany(
            """UPDATE messages SET sender_identity_id = ?, is_from_me = ?,
                   timestamp = ?, message_type = ?, raw_metadata = ?
               WHERE id = ?""",
            [
                (
                    identities.get(copy.sender),
                    copy.mine,
                    copy.time,
                    copy.type,
                    json.dumps(copy.metadata) if copy.metadata else None,
                    copy.ref,
                )
                for copy in known.copies
                if copy.changed
            ],
        )
        for copy, gain in gains:
            for file in gain.added:
                self._writer.add_attachment(conn, copy.ref, self._process(file, known))
            for ours, file in gain.found:
                attachment = self._process(file, known)
                conn.execute(
                    """UPDATE attachments SET source_path = ?, size_bytes = ?,
                           checksum = ?, is_missing = ? WHERE id = ?""",
                    (
                        attachment.source_path,
                        attachment.size_bytes,
                        attachment.checksum,
                        attachment.is_missing,
                        ours.ref,
                    ),
                )

    def _process(self, file: File, known: _Known) -> Any:
        return self._media.process(file.ref, Platform.INSTAGRAM, known.platform_id)

    def _save_names(
        self,
        conn: sqlite3.Connection,
        conversation_id: str,
        conversation: NormalizedConversation,
        known: _Known,
        roster: Roster,
        people: People,
        identities: Dict[str, str],
    ) -> None:
        """Remember who this export names, and show the newest name of a group."""
        if conversation_id not in self._named:
            conn.execute(
                "DELETE FROM conversation_names WHERE conversation_id = ? AND export_id = ?",
                (conversation_id, self._export_id),
            )
            self._named.add(conversation_id)
        names = [name for name in roster.names if name in identities]
        roles = {**{n: "other" for n in people.other}, **{n: "me" for n in people.me}}
        conn.executemany(
            "INSERT OR REPLACE INTO conversation_names VALUES (?, ?, ?, ?)",
            [
                (conversation_id, self._export_id, identities[name], roles.get(name))
                for name in names
            ],
        )
        conn.executemany(
            """INSERT OR IGNORE INTO conversation_participants
                   (id, conversation_id, identity_id) VALUES (?, ?, ?)""",
            [
                (str(uuid4()), conversation_id, identities[self._name(name)])
                for name in conversation.participant_identifiers
                if self._name(name) in identities
            ],
        )
        newest = max((r.key for r in known.rosters), default=("", ""))
        if conversation.name and self._key >= newest:
            conn.execute(
                "UPDATE conversations SET name = ? WHERE id = ?",
                (conversation.name, conversation_id),
            )

    def _is_from_other_account(
        self, conn: sqlite3.Connection, copy: Copy, conversation_id: str, is_group: bool
    ) -> bool:
        """Whether another account of the owner already got this group message."""
        message: NormalizedMessage = copy.ref
        if not is_group or not self._dedup.can_cross_accounts(message, copy.mine):
            return False
        if copy.sender not in self._aliases:
            rows = conn.execute(
                """SELECT b.identity_value FROM contact_identities a
                   JOIN contact_identities b ON b.contact_id = a.contact_id
                   WHERE a.platform = ? AND a.identity_value = ? AND b.platform = ?""",
                (INSTAGRAM, copy.sender, INSTAGRAM),
            )
            self._aliases[copy.sender] = sorted(
                {copy.sender, *(row[0] for row in rows)}
            )
        keys = [
            self._dedup.key(replace(message, sender_identifier=name))
            for name in self._aliases[copy.sender]
        ]
        rows = conn.execute(
            f"""SELECT v.platform_id FROM messages m
                JOIN conversations v ON v.id = m.conversation_id
                WHERE m.dedup_key IN ({','.join('?' * len(keys))})
                AND m.conversation_id != ? AND m.export_id IS NOT ?""",
            (*keys, conversation_id, self._export_id),
        )
        # If this account has the other group too, they are two messages
        return any(row[0] not in self._ids_in_export for row in rows)

    def _add(
        self,
        copy: Copy,
        platform_id: str,
        identities: Dict[str, str],
        used: Set[str],
        is_group: bool,
    ) -> None:
        """Queue a new message."""
        message: NormalizedMessage = copy.ref
        message.conversation_id = platform_id
        message.is_from_me = copy.mine
        attachments = [
            self._media.process(a, Platform.INSTAGRAM, platform_id)
            for a in message.attachments
        ]
        can_cross = is_group and self._dedup.can_cross_accounts(message, copy.mine)
        self._writer.write(
            canonical_id=free_id(message.generate_canonical_id(), used),
            message=message,
            sender_identity_id=identities.get(copy.sender),
            attachments=attachments,
            dedup_key=self._dedup.key(message) if can_cross else None,
            export_id=self._export_id,
        )


def free_id(base: str, used: Set[str]) -> str:
    """Number an ID if other messages already have it, and remember it."""
    number, candidate = 1, base
    while candidate in used:
        number += 1
        candidate = f"{base}:{number}"
    used.add(candidate)
    return candidate
