"""Bring Instagram messages from an older version into the current form."""

import json
import shutil
import sqlite3
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

from viewer.contacts.instagram_names import NameLinker, merge_deleted_users
from viewer.contacts.ownership import LINK_DMS
from viewer.contacts.stats import ContactStats
from viewer.db import clear_import_connection, set_import_connection
from viewer.db.connection import upgrade_schema
from viewer.db.enums import MessageType, Platform
from viewer.private import make_private_file
from viewer.processors.instagram_ids import (
    DELETED_USER,
    conversation_id,
    date_in_name,
    deleted_user_id,
    has_short_number,
)
from viewer.processors.types import AttachmentRef, NormalizedMessage

from .instagram_import import (
    INSTAGRAM,
    OTHER_VIEW,
    claim_for_owner,
    free_id,
    load_copies,
    needs_repair,
    tidy_participants,
)
from .instagram_matching import (
    Copy,
    Gain,
    People,
    Roster,
    combine,
    is_other_view,
    match,
)
from .message_writer import CONVERSATION_STATS

# Seconds to wait for others to finish writing
LOCK_TIMEOUT = 10.0


class RepairError(Exception):
    """The database can't be repaired now. Nothing was changed."""


@dataclass
class RepairReport:
    """What a repair did, or would do. Only counts, as messages are private."""

    needed: bool = True
    backup: Optional[Path] = None
    messages: int = 0
    conversations_joined: int = 0
    duplicates: int = 0
    files_moved: int = 0
    contacts_merged: int = 0
    similar_kept: int = 0
    short_numbers: int = 0


class _OneTransaction(sqlite3.Connection):
    """
    A connection where only finish() commits.

    The code for contacts and statistics commits what it did. Here, everything
    has to stay in one transaction.
    """

    def commit(self) -> None:
        pass

    def finish(self) -> None:
        self.execute("COMMIT")


@dataclass
class _Folder:
    """A conversation as older versions had it: one for each folder name."""

    id: str
    platform_id: str
    name: Optional[str]
    is_group: bool
    key: Tuple[str, str]
    copies: List[Copy]
    # Messages that were added together: (export, import), and their age
    batches: Dict[Tuple[Tuple[str, str], str, int], List[Copy]] = field(
        default_factory=dict
    )
    me: Set[str] = field(default_factory=set)
    other: Set[str] = field(default_factory=set)


def repair(database: Path, apply: bool = False) -> RepairReport:
    """
    Repair a database, or find out what that would change.

    Everything happens in one transaction. Without apply it is rolled back, so
    the counts are exact.

    Raises:
        RepairError: If an import is running, or the database is in use
    """
    with closing(
        sqlite3.connect(
            database,
            timeout=LOCK_TIMEOUT,
            factory=_OneTransaction,
            isolation_level=None,
        )
    ) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            # Nobody else can write from here on
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as e:
            raise RepairError(
                f"The database is in use ({e}). Stop the site first"
            ) from e
        try:
            report = _repair(conn, database, apply)
            if apply and report.needed:
                conn.finish()
            return report
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")


def _repair(conn: _OneTransaction, database: Path, apply: bool) -> RepairReport:
    upgrade_schema(conn)
    if conn.execute(
        "SELECT 1 FROM import_log WHERE status IN ('pending', 'running', 'indexing')"
    ).fetchone():
        raise RepairError(
            "An import is running, or was when the site stopped. In that case, "
            "start the site once, and stop it again"
        )
    if not needs_repair(conn):
        return RepairReport(needed=False)

    report = RepairReport(backup=_back_up(database) if apply else None)
    set_import_connection(conn)
    try:
        # IDs change before what refers to them does
        conn.execute("PRAGMA defer_foreign_keys = ON")
        # Checking references needs indexes that cover all messages. The text never
        # changes here, so the search index doesn't need to be written again.
        conn.execute("CREATE INDEX repair_targets ON messages(reaction_target_id)")
        conn.execute("CREATE INDEX repair_sources ON messages(source_identity_id)")
        trigger = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'messages_au'"
        ).fetchone()[0]
        conn.execute("DROP TRIGGER messages_au")

        _Repair(conn, report).run()

        conn.execute(trigger)
        conn.execute("DROP INDEX repair_targets")
        conn.execute("DROP INDEX repair_sources")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RepairError("The result would have broken references")
    finally:
        clear_import_connection()
    return report


def _back_up(database: Path) -> Path:
    """Copy the database as it was before the transaction."""
    size = sum(
        path.stat().st_size
        for path in (database, Path(f"{database}-wal"))
        if path.exists()
    )
    if shutil.disk_usage(database.parent).free < 2 * size:
        raise RepairError("There isn't enough space for a backup of the database")
    now = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = database.with_name(f"{database.name}.backup-{now}")
    partial = Path(f"{backup}.partial")
    make_private_file(partial)
    try:
        with closing(sqlite3.connect(database)) as source:
            with closing(sqlite3.connect(partial)) as target:
                source.backup(target)
        partial.rename(backup)
    finally:
        partial.unlink(missing_ok=True)
    return backup


class _Repair:
    """The steps of a repair, inside its transaction."""

    def __init__(self, conn: sqlite3.Connection, report: RepairReport):
        self._conn = conn
        self._report = report
        self._linker = NameLinker()
        self._exports: Dict[Optional[str], Tuple[str, str]] = {None: ("", "")}
        self._imports: List[str] = []
        # IDs of the messages of the conversation that was written last
        self._new_ids: Dict[str, str] = {}

    def run(self) -> None:
        conn, report = self._conn, self._report
        total = "SELECT COUNT(*) FROM messages"
        before = conn.execute(total).fetchone()[0]
        self._date_exports()
        self._imports = sorted(
            _utc(row[0]) for row in conn.execute("SELECT started_at FROM import_log")
        )
        merge_deleted_users()
        conn.execute("CREATE TEMP TABLE repaired_ids (old TEXT PRIMARY KEY, new TEXT)")
        for folders in self._threads():
            self._repair_thread(folders)
        conn.execute("""
            UPDATE messages SET reaction_target_id = (
                SELECT new FROM repaired_ids WHERE old = reaction_target_id)
            WHERE reaction_target_id IN (SELECT old FROM repaired_ids)""")
        conn.execute("DROP TABLE repaired_ids")

        report.contacts_merged = self._linker.link()
        conn.execute(f"{LINK_DMS} AND platform = ?", (INSTAGRAM,))
        conn.execute(f"{CONVERSATION_STATS} WHERE platform = ?", (INSTAGRAM,))
        conn.execute("""
            UPDATE exports SET message_count = (
                SELECT COUNT(*) FROM messages WHERE export_id = exports.id)""")
        ContactStats().recalculate_all()

        if conn.execute(total).fetchone()[0] != before - report.duplicates:
            raise RepairError("The number of messages would not add up")

    def _date_exports(self) -> None:
        """Find out how old each export is, as the import does it."""
        rows = self._conn.execute(
            """SELECT e.id, e.path, e.full_path,
                      (SELECT MAX(timestamp) FROM messages WHERE export_id = e.id) AS newest
               FROM exports e WHERE e.platform = ?""",
            (INSTAGRAM,),
        ).fetchall()
        for row in rows:
            name = Path(row["full_path"]).name
            made = (
                date_in_name(name) or date_in_name(row["path"]) or row["newest"] or ""
            )
            self._exports[row["id"]] = (made, row["path"])
            self._conn.execute(
                "UPDATE exports SET exported_at = ? WHERE id = ?", (made, row["id"])
            )

    def _threads(self) -> Iterator[List[sqlite3.Row]]:
        threads: Dict[str, List[sqlite3.Row]] = defaultdict(list)
        for row in self._conn.execute(
            "SELECT * FROM conversations WHERE platform = ? ORDER BY created_at, id",
            (INSTAGRAM,),
        ).fetchall():
            platform_id = row["platform_id"] or row["id"]
            self._report.short_numbers += has_short_number(platform_id)
            threads[conversation_id(platform_id)].append(row)
        yield from threads.values()

    def _repair_thread(self, rows: List[sqlite3.Row]) -> None:
        folders = [self._read(row) for row in rows]
        # The largest one stays, so that most links to it do
        folders.sort(key=lambda f: -len(f.copies))
        platform_id = conversation_id(folders[0].platform_id)
        if any(folder.is_group for folder in folders):
            self._join(folders, platform_id)
            return
        views: List[List[_Folder]] = []
        for folder in folders:
            for view in views:
                me = set().union(*(f.me for f in view))
                other = set().union(*(f.other for f in view))
                if not is_other_view(me, other, folder.me, folder.other):
                    view.append(folder)
                    break
            else:
                views.append([folder])
        for number, view in enumerate(views):
            suffix = (
                "" if number == 0 else OTHER_VIEW if number == 1 else f":{number + 1}"
            )
            self._join(view, platform_id + suffix)

    def _read(self, row: sqlite3.Row) -> _Folder:
        folder = _Folder(
            id=row["id"],
            platform_id=row["platform_id"] or row["id"],
            name=row["name"],
            is_group=bool(row["is_group"]),
            key=self._exports.get(row["export_id"], ("", "")),
            copies=load_copies(self._conn, row["id"]),
        )
        added = {
            r["id"]: (r["export_id"], r["created_at"])
            for r in self._conn.execute(
                "SELECT id, export_id, created_at FROM messages WHERE conversation_id = ?",
                (row["id"],),
            )
        }
        for copy in folder.copies:
            for reaction in copy.metadata.get("inline_reactions") or []:
                reactor = reaction.get("reactor") or ""
                if reactor.startswith(DELETED_USER):
                    old_folder = reactor[len(DELETED_USER) :]
                    reaction["reactor"] = deleted_user_id(conversation_id(old_folder))
            # A newer export can have replaced an older one in the same place,
            # so messages only belong together if one import added them
            export, created = added[copy.ref]
            run = bisect_right(self._imports, _utc(created))
            key = (self._exports.get(export, ("", "")), export or "", run)
            folder.batches.setdefault(key, []).append(copy)
        folder.me = {c.sender for c in folder.copies if c.mine and c.sender}
        # Messages of the owner under another name look like a second person.
        # Then nothing is assumed, and the messages have to tell
        others = {c.sender for c in folder.copies if c.sender} - folder.me
        if len(others) == 1 and not folder.is_group:
            folder.other = others
        return folder

    def _join(self, folders: List[_Folder], platform_id: str) -> None:
        """Make one conversation of several, and remove duplicates."""
        conn, report = self._conn, self._report
        kept = folders[0]
        is_group = any(folder.is_group for folder in folders)
        report.conversations_joined += len(folders) - 1

        senders = {c.sender for f in folders for c in f.copies if c.sender}
        identities, contacts, owned = self._look_up(senders)
        result: List[Copy] = []
        duplicates: List[Copy] = []
        gains: List[Tuple[Copy, Gain]] = []
        rosters: List[Tuple[str, Roster]] = []
        people: Optional[People] = None
        batches = sorted(
            (
                (key, folder.id, copies)
                for folder in folders
                for key, copies in folder.batches.items()
            ),
            key=lambda batch: batch[:2],
        )
        for (key, export, _), _, copies in batches:
            roster = Roster(frozenset(c.sender for c in copies if c.sender), key)
            people = People(
                is_group,
                [r for other_export, r in rosters if other_export != export],
                roster,
                me=set().union(*(f.me for f in folders)),
                other=set() if is_group else set().union(*(f.other for f in folders)),
                contacts=contacts,
                owned=owned,
                before=people,
            )
            matches = match(result, copies, people)
            waiting = (
                {
                    copy.bucket()
                    for number, copy in enumerate(result)
                    if number not in matches.values()
                }
                if len(matches) < len(copies)
                else set()
            )
            for position, copy in enumerate(copies):
                if position in matches:
                    stored = result[matches[position]]
                    gains.append((stored, combine(stored, copy, people)))
                    duplicates.append(copy)
                else:
                    result.append(copy)
                    report.similar_kept += copy.bucket() in waiting
            rosters.append((export, roster))
        if people:
            claim_for_owner(result, people)

        for stored, gain in gains:
            for ours, theirs in gain.found:
                conn.execute("DELETE FROM attachments WHERE id = ?", (ours.ref,))
            for file in gain.added + [theirs for _, theirs in gain.found]:
                conn.execute(
                    "UPDATE attachments SET message_id = ? WHERE id = ?",
                    (stored.ref, file.ref),
                )
                report.files_moved += 1
        self._write_messages(kept.id, platform_id, result, identities)
        targets = {copy.ref: copy.ref for copy in result}
        for (stored, _), copy in zip(gains, duplicates):
            targets[copy.ref] = stored.ref
        conn.executemany(
            "DELETE FROM messages WHERE id = ?", [(copy.ref,) for copy in duplicates]
        )
        conn.executemany(
            "INSERT INTO repaired_ids VALUES (?, ?)",
            [(old, self._new_ids[target]) for old, target in targets.items()],
        )
        report.duplicates += len(duplicates)
        report.messages += len(result)
        self._write_conversation(kept, folders, platform_id, is_group)
        if people:
            self._write_names(kept.id, rosters, people, identities)
            tidy_participants(conn, kept.id, people, identities)
            self._linker.add(people, identities)
            for copy in result:
                if copy.newer_sender and copy.sender in identities:
                    self._linker.rename_sender(
                        self._new_ids[copy.ref],
                        identities[copy.sender],
                        identities[copy.newer_sender],
                    )

    def _look_up(
        self, names: Set[str]
    ) -> Tuple[Dict[str, str], Dict[str, str], Set[str]]:
        identities, contacts, owned = {}, {}, set()
        for name in names:
            row = self._conn.execute(
                """SELECT i.id, i.contact_id, c.is_me
                   FROM contact_identities i JOIN contacts c ON c.id = i.contact_id
                   WHERE i.platform = ? AND i.identity_value = ?""",
                (INSTAGRAM, name),
            ).fetchone()
            identities[name], contacts[name] = row["id"], row["contact_id"]
            if row["is_me"]:
                owned.add(name)
        return identities, contacts, owned

    def _write_messages(
        self,
        conversation: str,
        platform_id: str,
        copies: List[Copy],
        identities: Dict[str, str],
    ) -> None:
        used: Set[str] = set()
        self._new_ids = {
            copy.ref: free_id(_message(copy, platform_id).generate_canonical_id(), used)
            for copy in copies
        }
        self._conn.executemany(
            """UPDATE messages SET id = ?, conversation_id = ?, sender_identity_id = ?,
                   is_from_me = ?, timestamp = ?, message_type = ?, raw_metadata = ?
               WHERE id = ?""",
            [
                (
                    self._new_ids[copy.ref],
                    conversation,
                    identities.get(copy.sender),
                    copy.mine,
                    copy.time,
                    copy.type,
                    json.dumps(copy.metadata) if copy.metadata else None,
                    copy.ref,
                )
                for copy in copies
            ],
        )
        self._conn.executemany(
            "UPDATE attachments SET message_id = ? WHERE message_id = ?",
            [(self._new_ids[copy.ref], copy.ref) for copy in copies if copy.files],
        )

    def _write_conversation(
        self, kept: _Folder, folders: List[_Folder], platform_id: str, is_group: bool
    ) -> None:
        conn = self._conn
        for folder in folders:
            if folder is kept:
                continue
            conn.execute(
                """UPDATE OR IGNORE conversation_participants SET conversation_id = ?
                   WHERE conversation_id = ?""",
                (kept.id, folder.id),
            )
            conn.execute(
                """UPDATE conversations SET
                       photo_data = COALESCE(photo_data, (
                           SELECT photo_data FROM conversations WHERE id = ?)),
                       created_at = MIN(created_at, (
                           SELECT created_at FROM conversations WHERE id = ?))
                   WHERE id = ?""",
                (folder.id, folder.id, kept.id),
            )
            conn.execute("DELETE FROM conversations WHERE id = ?", (folder.id,))
        named = [folder for folder in folders if folder.name]
        name = max(named, key=lambda f: f.key).name if named else None
        conn.execute(
            "UPDATE conversations SET platform_id = ?, name = ?, is_group = ? WHERE id = ?",
            (platform_id, name, is_group, kept.id),
        )

    def _write_names(
        self,
        conversation: str,
        rosters: List[Tuple[str, Roster]],
        people: People,
        identities: Dict[str, str],
    ) -> None:
        roles = {**{n: "other" for n in people.other}, **{n: "me" for n in people.me}}
        self._conn.executemany(
            "INSERT OR REPLACE INTO conversation_names VALUES (?, ?, ?, ?)",
            [
                (conversation, export, identities[name], roles.get(name))
                for export, roster in rosters
                if export
                for name in roster.names
            ],
        )


def _message(copy: Copy, platform_id: str) -> NormalizedMessage:
    """Return what the ID of a message is made from."""
    return NormalizedMessage(
        platform=Platform.INSTAGRAM,
        conversation_id=platform_id,
        sender_identifier=copy.sender,
        timestamp=datetime.fromisoformat(copy.time),
        message_type=MessageType(copy.type),
        text=copy.text,
        reaction_type=copy.reaction,
        attachments=[AttachmentRef(Path(name), name) for name in copy.files],
        raw_metadata={"parent_timestamp": copy.metadata.get("parent_timestamp", "")},
    )


def _utc(value: str) -> str:
    """Bring the two forms that the database has dates in into one."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    # SQLite's datetime('now') has no fractions
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
