"""Media gallery endpoints for unified media browsing."""

import json
import sqlite3
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Query, HTTPException, Response
from pydantic import BaseModel

from viewer.db import get_connection
from viewer.processed import Key, ProcessedFile, find_processed, media_url, thumbnail_url
from viewer.api.utils.http import date_bounds, in_clause, like_contains, split_list
from viewer.api.utils.message_details import (
    AttachmentInfo,
    ReactionInfo,
    fetch_attachments,
    fetch_reactions,
    parse_metadata,
)

router = APIRouter()


# =============================================================================
# PYDANTIC MODELS
# =============================================================================


class ContactInfo(BaseModel):
    id: str
    display_name: Optional[str]
    photo_url: Optional[str]


class SenderInfo(BaseModel):
    id: Optional[str]
    display_name: Optional[str]
    photo_url: Optional[str]


class MediaItem(BaseModel):
    id: str
    filename: Optional[str]
    mime_type: Optional[str]
    size_bytes: Optional[int]
    width: Optional[int]
    height: Optional[int]
    duration_ms: Optional[int]
    is_video: bool
    thumbnail_url: Optional[str]
    media_url: str
    timestamp: str
    platform: str
    message_id: Optional[str]  # None if it doesn't belong to a message
    conversation_id: Optional[str]
    conversation_name: Optional[str]
    is_group: bool
    contact: Optional[ContactInfo]
    sender: Optional[SenderInfo]  # Who sent this media (for group chats)
    is_from_me: bool
    caption: Optional[str] = None  # Only without a message, as are the albums
    albums: List[str] = []


class MediaListResponse(BaseModel):
    items: List[MediaItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class MessageContext(BaseModel):
    """Message context for media detail view - matches MessageBubble component expectations."""
    id: str
    text: Optional[str]  # renamed from content to match MessageBubble
    timestamp: str
    is_from_me: bool
    sender: Optional[str]  # sender name for display
    is_target: bool
    platform: str  # needed for platform-specific styling
    attachments: List[AttachmentInfo] = []  # full attachment objects
    reactions: List[ReactionInfo] = []  # reaction objects
    raw_metadata: Optional[Dict[str, Any]] = None  # for shared_content, deleted_share detection
    system_action: Optional[str] = None
    message_type: Optional[str] = None  # for unavailable_content detection


class MediaDetailResponse(MediaItem):
    message_context: List[MessageContext]


class MediaStatsResponse(BaseModel):
    total: int
    by_platform: dict
    by_type: dict


# =============================================================================
# QUERIES
# =============================================================================

_ATTACHMENTS = """
    SELECT 
        a.id,
        a.original_filename,
        a.mime_type,
        a.size_bytes,
        a.width,
        a.height,
        a.duration_ms,
        a.checksum,
        a.is_missing,
        m.id as message_id,
        m.timestamp,
        m.is_from_me,
        m.platform,
        m.conversation_id,
        c.name as conversation_name,
        c.is_group,
        c.contact_id,
        ct.display_name as contact_display_name,
        ct.photo_data IS NOT NULL as has_photo,
        -- Sender info (for group chats)
        sender_ci.contact_id as sender_contact_id,
        sender_ct.display_name as sender_contact_name,
        sender_ci.display_name as sender_name,
        sender_ci.identity_value as sender_identity,
        sender_ct.photo_data IS NOT NULL as sender_has_photo,
        NULL as caption,
        NULL as albums
    FROM attachments a
    JOIN messages m ON a.message_id = m.id
    JOIN conversations c ON m.conversation_id = c.id
    LEFT JOIN contacts ct ON c.contact_id = ct.id
    LEFT JOIN contact_identities sender_ci ON m.sender_identity_id = sender_ci.id
    LEFT JOIN contacts sender_ct ON sender_ci.contact_id = sender_ct.id
"""

# Photos and videos without a message, with the same columns
_MEDIA_ITEMS = """
    SELECT 
        a.id,
        a.original_filename,
        a.mime_type,
        a.size_bytes,
        a.width,
        a.height,
        a.duration_ms,
        a.checksum,
        FALSE as is_missing,
        NULL as message_id,
        a.timestamp,
        TRUE as is_from_me,
        a.platform,
        NULL as conversation_id,
        NULL as conversation_name,
        FALSE as is_group,
        NULL as contact_id,
        NULL as contact_display_name,
        FALSE as has_photo,
        NULL as sender_contact_id,
        NULL as sender_contact_name,
        NULL as sender_name,
        NULL as sender_identity,
        FALSE as sender_has_photo,
        a.caption,
        a.albums
    FROM media_items a
"""


def _find_processed(
    conn: sqlite3.Connection, rows: List[sqlite3.Row]
) -> Dict[Key, ProcessedFile]:
    return find_processed(conn, [(row["platform"], row["checksum"]) for row in rows])


def _describe(row: sqlite3.Row, processed: Dict[Key, ProcessedFile]) -> Dict[str, Any]:
    """Return the fields of a MediaItem. processed is from _find_processed()."""
    # Contact info (for DM conversations - the other party)
    contact = None
    if row["contact_id"]:
        contact = ContactInfo(
            id=row["contact_id"],
            display_name=row["contact_display_name"],
            photo_url=(
                f"/api/media/contacts/{row['contact_id']}/photo" if row["has_photo"] else None
            ),
        )

    # Sender info (who actually sent this message - useful for groups)
    sender = None
    sender_name = row["sender_contact_name"] or row["sender_name"] or row["sender_identity"]
    if row["sender_contact_id"] and sender_name:
        sender = SenderInfo(
            id=row["sender_contact_id"],
            display_name=sender_name,
            photo_url=(
                f"/api/media/contacts/{row['sender_contact_id']}/photo"
                if row["sender_has_photo"]
                else None
            ),
        )

    # Always provide thumbnail_url for images/videos - they're generated on-demand
    mime_type = row["mime_type"] or ""
    url = media_url(row["id"], processed.get((row["platform"], row["checksum"])))
    return {
        "id": row["id"],
        "filename": row["original_filename"],
        "mime_type": row["mime_type"],
        "size_bytes": row["size_bytes"],
        "width": row["width"],
        "height": row["height"],
        "duration_ms": row["duration_ms"],
        "is_video": mime_type.startswith("video/"),
        "thumbnail_url": (
            thumbnail_url(url) if mime_type.startswith(("image/", "video/")) else None
        ),
        "media_url": url,
        "timestamp": row["timestamp"],
        "platform": row["platform"],
        "message_id": row["message_id"],
        "conversation_id": row["conversation_id"],
        "conversation_name": row["conversation_name"],
        "is_group": bool(row["is_group"]),
        "contact": contact,
        "sender": sender,
        "is_from_me": bool(row["is_from_me"]),
        "caption": row["caption"],
        "albums": json.loads(row["albums"] or "[]"),
    }


# =============================================================================
# ENDPOINTS
# =============================================================================


@router.get("/api/media/gallery", response_model=MediaListResponse)
def list_media(
    platform: Optional[str] = Query(None, description="Filter by platforms (comma-separated)"),
    type: Optional[str] = Query(
        None, pattern="^(photo|video)$", description="Filter by type: 'photo' or 'video'"
    ),
    contact_id: Optional[str] = Query(None, description="Filter by contact ID"),
    search: Optional[str] = Query(None, description="Search by contact, group or sender name"),
    date_from: Optional[str] = Query(None, description="ISO 8601 date, inclusive"),
    date_to: Optional[str] = Query(None, description="ISO 8601 date, inclusive"),
    limit: int = Query(50, ge=1, le=100, description="Items per page"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    sort: str = Query("newest", pattern="^(newest|oldest)$", description="Sort order: 'newest' or 'oldest'"),
):
    """List media items with filtering and pagination."""

    with get_connection() as conn:
        parts = [_ATTACHMENTS]
        # Others have no contact and no names
        if not contact_id and not search:
            parts.append(_MEDIA_ITEMS)
        query = f"""
            SELECT * FROM ({" UNION ALL ".join(parts)})
            WHERE is_missing = FALSE
              AND (mime_type LIKE 'image/%' OR mime_type LIKE 'video/%')
        """
        params = []

        # Apply filters
        platforms = split_list(platform)
        if platforms:
            query += f" AND {in_clause('platform', platforms)}"
            params.extend(platforms)

        if type == "photo":
            query += " AND mime_type LIKE 'image/%'"
        elif type == "video":
            query += " AND mime_type LIKE 'video/%'"

        if contact_id:
            query += " AND contact_id = ?"
            params.append(contact_id)

        if search:
            names = (
                "contact_display_name", "conversation_name", "sender_contact_name", "sender_name"
            )
            query += f" AND ({' OR '.join(f'{name} LIKE ? ESCAPE ?' for name in names)})"
            for _ in names:
                params.extend([like_contains(search), "\\"])

        for operator, timestamp in date_bounds(date_from, date_to):
            query += f" AND timestamp {operator} ?"
            params.append(timestamp)

        # Count total
        count_query = f"SELECT COUNT(*) as count FROM ({query})"
        total = conn.execute(count_query, params).fetchone()["count"]

        # Sort and paginate
        order = "DESC" if sort == "newest" else "ASC"
        query += f" ORDER BY timestamp {order}, id {order} LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = conn.execute(query, params).fetchall()

        processed = _find_processed(conn, rows)
        items = [MediaItem(**_describe(row, processed)) for row in rows]

        return MediaListResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + limit) < total,
        )


@router.get("/api/media/gallery/stats", response_model=MediaStatsResponse)
def get_media_stats(response: Response):
    """Get aggregate statistics for media filtering."""
    response.headers["Cache-Control"] = "no-store"

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT platform, substr(mime_type, 1, 6) = 'video/' as is_video, COUNT(*) as count
            FROM (
                SELECT m.platform, a.mime_type
                FROM attachments a
                JOIN messages m ON a.message_id = m.id
                WHERE a.is_missing = FALSE
                UNION ALL
                SELECT platform, mime_type FROM media_items
            )
            WHERE mime_type LIKE 'image/%' OR mime_type LIKE 'video/%'
            GROUP BY 1, 2
        """
        ).fetchall()
        total = 0
        by_platform: Dict[str, int] = {}
        by_type: Dict[str, int] = {}
        for row in rows:
            kind = "video" if row["is_video"] else "photo"
            total += row["count"]
            by_platform[row["platform"]] = by_platform.get(row["platform"], 0) + row["count"]
            by_type[kind] = by_type.get(kind, 0) + row["count"]

        return MediaStatsResponse(
            total=total,
            by_platform=by_platform,
            by_type=by_type,
        )


@router.get("/api/media/gallery/{attachment_id}", response_model=MediaDetailResponse)
def get_media_detail(attachment_id: str):
    """Get full details for a media item including message context."""

    with get_connection() as conn:
        # Get the attachment and related data
        row = None
        for part in (_ATTACHMENTS, _MEDIA_ITEMS):
            row = row or conn.execute(f"{part} WHERE a.id = ?", (attachment_id,)).fetchone()

        if not row:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "MEDIA_NOT_FOUND",
                        "message": f"Media item {attachment_id} not found",
                        "details": {},
                    }
                },
            )

        processed = _find_processed(conn, [row])
        if row["message_id"] is None:
            return MediaDetailResponse(**_describe(row, processed), message_context=[])

        # Get message context (messages around the target message)
        # Select 5 messages before and 5 messages after the target, ensuring target is included
        context_rows = conn.execute(
            """
            WITH target AS (
                SELECT id, conversation_id, timestamp FROM messages WHERE id = ?
            ),
            before_target AS (
                SELECT m.id
                FROM messages m, target t
                WHERE m.conversation_id = t.conversation_id
                  AND (m.timestamp, m.id) < (t.timestamp, t.id)
                  AND m.message_type != 'reaction'
                ORDER BY m.timestamp DESC, m.id DESC
                LIMIT 5
            ),
            after_target AS (
                SELECT m.id
                FROM messages m, target t
                WHERE m.conversation_id = t.conversation_id
                  AND (m.timestamp, m.id) > (t.timestamp, t.id)
                  AND m.message_type != 'reaction'
                ORDER BY m.timestamp ASC, m.id ASC
                LIMIT 5
            ),
            context_ids AS (
                SELECT id FROM before_target
                UNION ALL
                SELECT id FROM target
                UNION ALL
                SELECT id FROM after_target
            )
            SELECT 
                m.id,
                m.text,
                m.timestamp,
                m.is_from_me,
                m.platform,
                m.message_type,
                m.system_action,
                m.raw_metadata,
                COALESCE(NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value, 'Unknown') as sender_name
            FROM context_ids cid
            JOIN messages m ON m.id = cid.id
            LEFT JOIN contact_identities ci ON m.sender_identity_id = ci.id
            LEFT JOIN contacts ct ON ci.contact_id = ct.id
            ORDER BY m.timestamp, m.id
        """,
            (row["message_id"],),
        ).fetchall()

        attachments = fetch_attachments(conn, [ctx_row["id"] for ctx_row in context_rows])
        reactions = fetch_reactions(conn, context_rows)

        message_context = []
        for ctx_row in context_rows:
            ctx = MessageContext(
                id=ctx_row["id"],
                text=ctx_row["text"],
                timestamp=ctx_row["timestamp"],
                is_from_me=bool(ctx_row["is_from_me"]),
                sender="Me" if ctx_row["is_from_me"] else ctx_row["sender_name"],
                is_target=(ctx_row["id"] == row["message_id"]),
                platform=ctx_row["platform"] or row["platform"],
                attachments=attachments.get(ctx_row["id"], []),
                reactions=reactions.get(ctx_row["id"], []),
                raw_metadata=parse_metadata(ctx_row["raw_metadata"]),
                message_type=ctx_row["message_type"],
                system_action=ctx_row["system_action"],
            )
            message_context.append(ctx)

        return MediaDetailResponse(**_describe(row, processed), message_context=message_context)
