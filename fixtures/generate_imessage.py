#!/usr/bin/env python3
"""
Synthetic iMessage exports, from an iPhone backup or a Mac.

    python generate_imessage.py [output_dir] [--source iphone|mac]
                                [--size small|medium|large] [--seed N]

What real exports look like, and what this reproduces:
- iPhone: SMS/sms.db with SMS/Attachments. Mac: chat.db with Attachments. The
  schema is the same. With the same seed the two hold the same conversations,
  like two backups of one account.
- Messages belong to chats through chat_message_join. Finished downloads have
  transfer_state 5.
- Times are nanoseconds since 2001. attachment.created_date is in seconds.
- Attachments/<2 hex digits>/<low digit in decimal>/<GUID>/<file>.
- Newer systems leave message.text empty and store it in attributedBody.
- A Live Photo is lp_image.HEIC plus lp_image.MOV. Only the HEIC is in the database.
- Also: a missing file, an unfinished download, an iCloud placeholder video,
  link-preview payloads, voice notes and contact cards.

The tables have their real names and the columns that matter here. Apple's own
message table has many more columns.
"""

import argparse
import plistlib
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

from fixture_common import (
    CAPTIONS, FRIENDS, OWNER, SIZES, TEXTS, UTC, Shot, add_standard_args,
    audio_bytes, camera_roll, fresh_dir, image_bytes, make_uuid, taken_before,
    timeline, write_bytes, write_text,
)  # fmt: skip

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)

SCHEMA = """
CREATE TABLE _SqliteDatabaseProperties (key TEXT, value TEXT, UNIQUE(key));
CREATE TABLE handle (ROWID INTEGER PRIMARY KEY AUTOINCREMENT UNIQUE, id TEXT NOT NULL,
    country TEXT, service TEXT NOT NULL, uncanonicalized_id TEXT, person_centric_id TEXT,
    UNIQUE (id, service));
CREATE TABLE chat (ROWID INTEGER PRIMARY KEY AUTOINCREMENT, guid TEXT UNIQUE NOT NULL,
    style INTEGER, state INTEGER, account_id TEXT, properties BLOB, chat_identifier TEXT,
    service_name TEXT, room_name TEXT, account_login TEXT, is_archived INTEGER DEFAULT 0,
    last_addressed_handle TEXT, display_name TEXT, group_id TEXT, is_filtered INTEGER DEFAULT 0,
    successful_query INTEGER, engram_id TEXT, server_change_token TEXT,
    ck_sync_state INTEGER DEFAULT 0, original_group_id TEXT,
    last_read_message_timestamp INTEGER DEFAULT 0, cloudkit_record_id TEXT,
    last_addressed_sim_id TEXT, is_blackholed INTEGER DEFAULT 0,
    syndication_date INTEGER DEFAULT 0, syndication_type INTEGER DEFAULT 0);
CREATE TABLE message (ROWID INTEGER PRIMARY KEY AUTOINCREMENT, guid TEXT UNIQUE NOT NULL,
    text TEXT, replace INTEGER DEFAULT 0, service_center TEXT, handle_id INTEGER DEFAULT 0,
    subject TEXT, country TEXT, attributedBody BLOB, version INTEGER DEFAULT 0,
    type INTEGER DEFAULT 0, service TEXT, account TEXT, account_guid TEXT,
    error INTEGER DEFAULT 0, date INTEGER, date_read INTEGER, date_delivered INTEGER,
    is_delivered INTEGER DEFAULT 0, is_finished INTEGER DEFAULT 0, is_emote INTEGER DEFAULT 0,
    is_from_me INTEGER DEFAULT 0, is_empty INTEGER DEFAULT 0, is_read INTEGER DEFAULT 0,
    is_sent INTEGER DEFAULT 0, has_dd_results INTEGER DEFAULT 0,
    cache_has_attachments INTEGER DEFAULT 0, cache_roomnames TEXT,
    item_type INTEGER DEFAULT 0, other_handle INTEGER DEFAULT 0, group_title TEXT,
    group_action_type INTEGER DEFAULT 0, balloon_bundle_id TEXT, payload_data BLOB,
    associated_message_guid TEXT, associated_message_type INTEGER DEFAULT 0,
    expressive_send_style_id TEXT, message_summary_info BLOB, destination_caller_id TEXT,
    thread_originator_guid TEXT, date_retracted INTEGER DEFAULT 0, date_edited INTEGER DEFAULT 0);
CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY AUTOINCREMENT, guid TEXT UNIQUE NOT NULL,
    created_date INTEGER DEFAULT 0, start_date INTEGER DEFAULT 0, filename TEXT, uti TEXT,
    mime_type TEXT, transfer_state INTEGER DEFAULT 0, is_outgoing INTEGER DEFAULT 0,
    user_info BLOB, transfer_name TEXT, total_bytes INTEGER DEFAULT 0,
    is_sticker INTEGER DEFAULT 0, sticker_user_info BLOB, attribution_info BLOB,
    hide_attachment INTEGER DEFAULT 0, ck_sync_state INTEGER DEFAULT 0,
    ck_server_change_token_blob BLOB, ck_record_id TEXT, original_guid TEXT UNIQUE NOT NULL,
    is_commsafety_sensitive INTEGER DEFAULT 0);
CREATE TABLE chat_handle_join (chat_id INTEGER REFERENCES chat (ROWID) ON DELETE CASCADE,
    handle_id INTEGER REFERENCES handle (ROWID) ON DELETE CASCADE, UNIQUE(chat_id, handle_id));
CREATE TABLE chat_message_join (chat_id INTEGER REFERENCES chat (ROWID) ON DELETE CASCADE,
    message_id INTEGER REFERENCES message (ROWID) ON DELETE CASCADE,
    message_date INTEGER DEFAULT 0, PRIMARY KEY (chat_id, message_id));
CREATE TABLE message_attachment_join (message_id INTEGER REFERENCES message (ROWID) ON DELETE CASCADE,
    attachment_id INTEGER REFERENCES attachment (ROWID) ON DELETE CASCADE,
    UNIQUE(message_id, attachment_id));
CREATE INDEX message_idx_date ON message(date);
CREATE INDEX message_idx_handle ON message(handle_id, date);
"""

TYPES = {
    ".heic": ("public.heic", "image/heic"),
    ".jpg": ("public.jpeg", "image/jpeg"),
    ".png": ("public.png", "image/png"),
    ".mov": ("com.apple.quicktime-movie", "video/quicktime"),
    ".caf": ("com.apple.coreaudio-format", "audio/x-caf"),
    ".vcf": ("public.vcard", "text/vcard"),
    ".pluginpayloadattachment": ("dyn.age81a5dzq7y066dbtf0g82peqf4hk2pcrvkbq5q", None),
}


def attributed_body(text: str) -> bytes:
    """Encode text the way NSArchiver stores an NSAttributedString."""
    raw = text.encode("utf-8")
    if len(raw) < 0x80:
        length = bytes([len(raw)])
    else:
        length = b"\x81" + len(raw).to_bytes(2, "little")
    return (
        b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00"
        b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+"
        + length + raw
        + b"\x86\x84\x02iI\x01" + bytes([min(len(text), 127)])
        + b"\x92\x84\x84\x84\x0cNSDictionary\x00\x94\x84\x01i\x01\x92\x84\x96\x96\x1d"
        b"__kIMMessagePartAttributeName\x86\x92\x84\x84\x84\x08NSNumber\x00\x84\x84\x07"
        b"NSValue\x00\x94\x84\x01*\x84\x99\x99\x00\x86\x86\x86"
    )  # fmt: skip


def contacts_vcf(people) -> str:
    cards = []
    for p in people:
        first, last = p.name.split(" ", 1)
        cards.append(
            f"BEGIN:VCARD\r\nVERSION:3.0\r\nN:{last};{first};;;\r\nFN:{p.name}\r\n"
            f"EMAIL;type=INTERNET;type=HOME;type=pref:{p.email}\r\n"
            f"TEL;type=CELL;type=VOICE;type=pref:{p.phone}\r\nEND:VCARD\r\n"
        )
    return "".join(cards)


def generate_imessage_fixture(
    output_dir: Path,
    size: str = "small",
    seed: int = 1,
    roll: Optional[List[Shot]] = None,
    source: str = "iphone",
) -> None:
    out = fresh_dir(Path(output_dir))
    rng = random.Random(f"imessage:{seed}")  # not the source, so both match
    cfg = SIZES[size]
    roll = roll if roll is not None else camera_roll(cfg["camera_roll"], seed)
    lives = [s for s in roll if s.live_video]
    plain = [s for s in roll if not s.live_video]

    iphone = source == "iphone"
    root = out / "SMS" if iphone else out
    prefix = "~/Library/SMS" if iphone else "~/Library/Messages"
    (root / "Attachments").mkdir(parents=True)
    db = sqlite3.connect(root / ("sms.db" if iphone else "chat.db"))
    db.executescript(SCHEMA)

    def insert(table: str, **values) -> int:
        marks = ", ".join("?" * len(values))
        sql = f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})"
        return db.execute(sql, list(values.values())).lastrowid

    insert("_SqliteDatabaseProperties", key="_ClientVersion", value="17010")

    # The last friend is reached by email and is not in the contacts file
    friends = FRIENDS[: cfg["conversations"]]
    address = {p: p.phone for p in friends}
    address[friends[-1]] = friends[-1].email
    service = {p: "SMS" if i == 1 else "iMessage" for i, p in enumerate(friends)}
    handle = {
        p: insert("handle", id=address[p], country="us", service=service[p]) for p in friends
    }

    # (members, group name or None)
    chats = [([p], None) for p in friends]
    chats += [(friends[:3], "Family Chat"), (friends[1:4], None)]
    counts = {"messages": 0, "attachments": 0, "live": 0}

    def add_attachment(message_id, when, from_me, name, data, state=5, video=None):
        guid = make_uuid(rng)
        first = f"{rng.randrange(256):02x}"
        relative = f"Attachments/{first}/{int(first[1], 16):02d}/{guid}/{name}"
        if data is not None:
            write_bytes(root / relative, data, when)
            if video:
                write_bytes((root / relative).with_name("lp_image.MOV"), video, when)
                counts["live"] += 1
        uti, mime = TYPES[Path(name).suffix.lower()]
        seconds = int((when - APPLE_EPOCH).total_seconds())
        attachment_id = insert(
            "attachment", guid=f"at_0_{guid}", original_guid=f"at_0_{guid}",
            created_date=seconds, start_date=seconds, filename=f"{prefix}/{relative}",
            uti=uti, mime_type=mime, transfer_state=state, is_outgoing=int(from_me),
            transfer_name=name, total_bytes=len(data or b"") or 48213,
            hide_attachment=int(name.endswith("pluginPayloadAttachment")),
        )  # fmt: skip
        insert("message_attachment_join", message_id=message_id, attachment_id=attachment_id)
        counts["attachments"] += 1

    # ROWIDs follow arrival order across all chats, not chat by chat
    chat_rows, queue = [], []
    for number, (members, name) in enumerate(chats):
        group = len(members) > 1
        identifier = f"chat{rng.randrange(10**17, 10**18)}" if group else address[members[0]]
        kind = "iMessage" if group else service[members[0]]
        chat_id = insert(
            "chat", guid=f"{kind};{'+' if group else '-'};{identifier}",
            style=43 if group else 45, state=3, chat_identifier=identifier,
            service_name=kind, room_name=identifier if group else None,
            account_login=f"E:{OWNER.email}", display_name=name if group else "",
            group_id=make_uuid(rng), last_addressed_handle=OWNER.phone,
        )  # fmt: skip
        for member in members:
            insert("chat_handle_join", chat_id=chat_id, handle_id=handle[member])
        chat_rows.append((chat_id, identifier if group else None, kind))
        queue += [(when, number, i) for i, when in enumerate(timeline(rng, cfg["messages"]))]

    for when, number, i in sorted(queue):
        members, _ = chats[number]
        chat_id, room, kind = chat_rows[number]
        from_me = rng.random() < 0.5
        sender = rng.choice(members)
        key = f"imessage-{seed}-{number}-{i}"
        files, text = [], rng.choice(TEXTS)

        if i % 6 == 1:
            shot = taken_before(plain, when, number * 3 + i)  # sent from the camera roll
            files = [dict(name=shot.name, data=shot.data)]
        elif i % 12 == 2:
            shot = taken_before(lives, when, number + i)
            files = [dict(name="lp_image.HEIC", data=shot.data, video=shot.live_video)]
        elif i == 3:  # several pictures in one message
            files = [dict(name=f"IMG_{7000 + number * 10 + n}.jpg", data=image_bytes(f"{key}-{n}")) for n in range(3)]
        elif i == 4:
            files = [dict(name=f"{make_uuid(rng)}.pluginPayloadAttachment", data=rng.randbytes(400))]
            text = "https://example.com/article-worth-reading"
        elif i == 5 and number % 2 == 0:
            files = [dict(name="Audio Message.caf", data=audio_bytes(key, ".caf"))]
        elif i == 6 and number == 0:  # deleted from disk, still in the database
            files = [dict(name="IMG_6001.jpg", data=None)]
        elif i == 6 and number == 1:  # never finished downloading
            files = [dict(name="IMG_6002.jpg", data=None, state=0)]
        elif i == 6 and number == 2:  # iCloud placeholder: not a playable video
            files = [dict(name="IMG_6003.MOV", data=rng.randbytes(2048))]
        elif i == 6 and number == 3:
            card = contacts_vcf([FRIENDS[-1]]).encode()
            files = [dict(name=f"{FRIENDS[-1].name}.vcf", data=card)]

        if files and i != 4:
            # Each attachment holds its place in the text with U+FFFC
            text = "\ufffc" * len(files) + rng.choice(CAPTIONS)
        ns = int((when - APPLE_EPOCH).total_seconds()) * 10**9 + rng.randrange(10**9)
        archived_only = when.year >= 2023  # iOS 16 / macOS 13 onwards
        message_id = insert(
            "message", guid=make_uuid(rng), text=None if archived_only else text,
            attributedBody=attributed_body(text), handle_id=0 if from_me and room else handle[sender],
            version=10, service=kind, account=f"E:{OWNER.email}", date=ns,
            date_read=0 if from_me else ns + 60 * 10**9, date_delivered=ns + 10**9 if from_me else 0,
            is_delivered=1, is_finished=1, is_from_me=int(from_me), is_read=int(not from_me),
            is_sent=int(from_me), cache_has_attachments=int(bool(files)), cache_roomnames=room,
            balloon_bundle_id="com.apple.messages.URLBalloonProvider" if i == 4 else None,
            destination_caller_id=OWNER.phone,
        )  # fmt: skip
        insert("chat_message_join", chat_id=chat_id, message_id=message_id, message_date=ns)
        counts["messages"] += 1
        for file in files:
            add_attachment(message_id, when - timedelta(seconds=1), from_me, **file)

    db.commit()
    db.close()

    if iphone:
        body = {"text": attributed_body("Running late, be there s")}
        draft = root / "Drafts" / address[friends[0]] / "composition.plist"
        write_bytes(draft, plistlib.dumps(body, fmt=plistlib.FMT_BINARY))
    write_text(out / "contacts.vcf", contacts_vcf(friends[:-1]))
    print(
        f"iMessage ({source}): {len(chats)} chats, {counts['messages']} messages, "
        f"{counts['attachments']} attachments, {counts['live']} Live Photos -> {out}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a synthetic iMessage export")
    add_standard_args(parser, "imessage-iph13p-20251101")
    parser.add_argument("--source", choices=["iphone", "mac"], default="iphone")
    a = parser.parse_args()
    generate_imessage_fixture(a.output_dir, a.size, a.seed, source=a.source)
