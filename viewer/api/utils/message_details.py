"""Attachments, reactions and names that go with messages in API responses."""

import json
import sqlite3
from typing import Any, Dict, Iterable, List, Optional

from pydantic import BaseModel

from viewer.contacts.normalizer import get_normalizer
from viewer.api.utils.http import in_clause
from viewer.api.utils.media import get_attachment_type
from viewer.processed import find_processed, media_url, thumbnail_url


class AttachmentInfo(BaseModel):
    """Attachment information."""
    id: str
    type: str  # image, video, audio, file
    url: Optional[str] = None  # None if file is missing
    thumbnail_url: Optional[str] = None
    filename: Optional[str] = None
    mime_type: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    size_bytes: Optional[int] = None


class ReactorInfo(BaseModel):
    """Who reacted to a message."""
    contact_id: str
    name: str


class ReactionInfo(BaseModel):
    """Reaction information aggregated."""
    emoji: str
    count: int
    reactors: List[ReactorInfo]


# iMessage reaction type to emoji mapping
IMESSAGE_REACTION_EMOJI = {
    "loved": "\u2764\ufe0f",      # Red heart
    "love": "\u2764\ufe0f",
    "liked": "\U0001F44D",         # Thumbs up
    "like": "\U0001F44D",
    "disliked": "\U0001F44E",      # Thumbs down
    "dislike": "\U0001F44E",
    "laughed": "\U0001F602",       # Face with tears of joy
    "laugh": "\U0001F602",
    "haha": "\U0001F602",
    "emphasized": "\u203C\ufe0f",  # Double exclamation mark
    "emphasis": "\u203C\ufe0f",
    "questioned": "\u2753",        # Question mark
    "question": "\u2753",
}


def parse_metadata(raw_metadata: Optional[str]) -> Optional[Dict[str, Any]]:
    """Parse the raw_metadata column, or return None if it holds nothing usable."""
    try:
        metadata = json.loads(raw_metadata) if raw_metadata else None
    except ValueError:
        return None
    return metadata if isinstance(metadata, dict) else None


def reaction_emoji(reaction_type: Optional[str]) -> str:
    """Convert a reaction type such as "love" or "emoji:🎉" to its emoji."""
    reaction_type = (reaction_type or "").removeprefix("emoji:")
    return IMESSAGE_REACTION_EMOJI.get(reaction_type.lower(), reaction_type)


def fetch_attachments(
    conn: sqlite3.Connection, message_ids: List[str]
) -> Dict[str, List[AttachmentInfo]]:
    """Fetch attachments by message ID, in the order they were sent."""
    result: Dict[str, List[AttachmentInfo]] = {}
    rows = conn.execute(
        f"""SELECT a.id, a.message_id, a.original_filename, a.mime_type, a.width,
                   a.height, a.size_bytes, a.is_missing, a.checksum, m.platform
            FROM attachments a
            LEFT JOIN messages m ON m.id = a.message_id
            WHERE {in_clause('a.message_id', message_ids)}
            ORDER BY a.rowid""",
        message_ids,
    ).fetchall()
    processed = find_processed(conn, [(r["platform"], r["checksum"]) for r in rows])
    for row in rows:
        mime_type = row["mime_type"] or ""
        file = processed.get((row["platform"], row["checksum"]))
        url = None if row["is_missing"] else media_url(row["id"], file)
        # Thumbnails are generated on demand
        has_thumbnail = url and mime_type.startswith(("image/", "video/"))
        result.setdefault(row["message_id"], []).append(AttachmentInfo(
            id=row["id"],
            type=get_attachment_type(row["mime_type"], row["original_filename"]),
            url=url,
            thumbnail_url=thumbnail_url(url) if has_thumbnail else None,
            filename=row["original_filename"],
            mime_type=row["mime_type"],
            width=row["width"],
            height=row["height"],
            size_bytes=row["size_bytes"],
        ))
    return result


def fetch_people(
    conn: sqlite3.Connection, platform: str, identifiers: Iterable[str]
) -> Dict[str, ReactorInfo]:
    """Look up people by the identifiers a platform's export uses for them."""
    normalized = {
        identifier: get_normalizer().normalize(identifier)[0] for identifier in identifiers
    }
    values = sorted({*normalized, *normalized.values()})
    if not values:
        return {}
    
    people = {
        row["identity_value"]: ReactorInfo(contact_id=row["contact_id"], name=row["name"])
        for row in conn.execute(
            f"""SELECT ci.identity_value, ci.contact_id,
                       CASE WHEN ct.is_me THEN 'Me' ELSE COALESCE(
                           NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value
                       ) END as name
                FROM contact_identities ci
                JOIN contacts ct ON ct.id = ci.contact_id
                WHERE ci.platform = ? AND {in_clause('ci.identity_value', values)}""",
            [platform, *values],
        )
    }
    return {
        identifier: person
        for identifier, value in normalized.items()
        if (person := people.get(identifier) or people.get(value))
    }


def fetch_reactions(
    conn: sqlite3.Connection, messages: List[sqlite3.Row]
) -> Dict[str, List[ReactionInfo]]:
    """
    Fetch reactions by message ID.
    
    They come from two sources:
    1. Reaction messages with reaction_target_id pointing to these messages
    2. inline_reactions in raw_metadata (Instagram, which has no message IDs)
    
    Args:
        conn: Database connection
        messages: Rows with id, platform and raw_metadata
    """
    # Message ID -> emoji -> who reacted, by contact or name
    reactions: Dict[str, Dict[str, Dict[str, ReactorInfo]]] = {}
    
    message_ids = [message["id"] for message in messages]
    rows = conn.execute(
        f"""SELECT m.reaction_target_id, m.reaction_type,
                   COALESCE(ci.contact_id, '') as contact_id,
                   CASE WHEN ct.is_me OR m.is_from_me THEN 'Me' ELSE COALESCE(
                       NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value, 'Unknown'
                   ) END as name
            FROM messages m
            LEFT JOIN contact_identities ci ON m.sender_identity_id = ci.id
            LEFT JOIN contacts ct ON ci.contact_id = ct.id
            WHERE {in_clause('m.reaction_target_id', message_ids)}
              AND m.message_type = 'reaction'
            ORDER BY m.timestamp, m.rowid""",
        message_ids,
    )
    for row in rows:
        reaction_type = row["reaction_type"] or ""
        emoji = reaction_emoji(reaction_type.removeprefix("remove_"))
        if not emoji:
            continue
        reactors = reactions.setdefault(row["reaction_target_id"], {}).setdefault(emoji, {})
        person = row["contact_id"] or row["name"]
        if reaction_type.startswith("remove_"):
            reactors.pop(person, None)
        else:
            reactors[person] = ReactorInfo(contact_id=row["contact_id"], name=row["name"])
    
    inline = {
        message["id"]: (parse_metadata(message["raw_metadata"]) or {}).get("inline_reactions") or []
        for message in messages
    }
    people = fetch_people(
        conn,
        "instagram",
        {item["reactor"] for items in inline.values() for item in items if item.get("reactor")},
    )
    for message_id, items in inline.items():
        for item in items:
            emoji = reaction_emoji(item.get("emoji"))
            reactor = item.get("reactor") or "Unknown"
            if emoji:
                reactions.setdefault(message_id, {}).setdefault(emoji, {})[reactor] = (
                    people.get(reactor) or ReactorInfo(contact_id="", name=reactor)
                )
    
    return {
        message_id: [
            ReactionInfo(emoji=emoji, count=len(reactors), reactors=list(reactors.values()))
            for emoji, reactors in by_emoji.items()
            if reactors
        ]
        for message_id, by_emoji in reactions.items()
    }
