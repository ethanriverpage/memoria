"""Media gallery endpoints for unified media browsing."""

from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Query, HTTPException, Response
from pydantic import BaseModel

from viewer.db import get_connection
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
    message_id: str
    conversation_id: str
    conversation_name: Optional[str]
    is_group: bool
    contact: Optional[ContactInfo]
    sender: Optional[SenderInfo]  # Who sent this media (for group chats)
    is_from_me: bool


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
        # Build query - include sender info for group chats
        query = """
            SELECT 
                a.id,
                a.original_filename,
                a.mime_type,
                a.size_bytes,
                a.width,
                a.height,
                a.duration_ms,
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
                COALESCE(
                    NULLIF(sender_ct.display_name, ''), sender_ci.display_name, sender_ci.identity_value
                ) as sender_display_name,
                sender_ct.photo_data IS NOT NULL as sender_has_photo
            FROM attachments a
            JOIN messages m ON a.message_id = m.id
            JOIN conversations c ON m.conversation_id = c.id
            LEFT JOIN contacts ct ON c.contact_id = ct.id
            LEFT JOIN contact_identities sender_ci ON m.sender_identity_id = sender_ci.id
            LEFT JOIN contacts sender_ct ON sender_ci.contact_id = sender_ct.id
            WHERE a.is_missing = FALSE
              AND (a.mime_type LIKE 'image/%' OR a.mime_type LIKE 'video/%')
        """
        params = []

        # Apply filters
        platforms = split_list(platform)
        if platforms:
            query += f" AND {in_clause('m.platform', platforms)}"
            params.extend(platforms)

        if type == "photo":
            query += " AND a.mime_type LIKE 'image/%'"
        elif type == "video":
            query += " AND a.mime_type LIKE 'video/%'"

        if contact_id:
            query += " AND c.contact_id = ?"
            params.append(contact_id)

        if search:
            names = ("ct.display_name", "c.name", "sender_ct.display_name", "sender_ci.display_name")
            query += f" AND ({' OR '.join(f'{name} LIKE ? ESCAPE ?' for name in names)})"
            for _ in names:
                params.extend([like_contains(search), "\\"])

        for operator, timestamp in date_bounds(date_from, date_to):
            query += f" AND m.timestamp {operator} ?"
            params.append(timestamp)

        # Count total
        count_query = f"SELECT COUNT(*) as count FROM ({query})"
        total = conn.execute(count_query, params).fetchone()["count"]

        # Sort and paginate
        order = "DESC" if sort == "newest" else "ASC"
        query += f" ORDER BY m.timestamp {order}, a.id {order} LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = conn.execute(query, params).fetchall()

        items = []
        for row in rows:
            is_video = (row["mime_type"] or "").startswith("video/")

            # Contact info (for DM conversations - the other party)
            contact = None
            if row["contact_id"]:
                contact = ContactInfo(
                    id=row["contact_id"],
                    display_name=row["contact_display_name"],
                    photo_url=(
                        f"/api/media/contacts/{row['contact_id']}/photo"
                        if row["has_photo"]
                        else None
                    ),
                )

            # Sender info (who actually sent this message - useful for groups)
            sender = None
            if row["sender_contact_id"] and row["sender_display_name"]:
                sender = SenderInfo(
                    id=row["sender_contact_id"],
                    display_name=row["sender_display_name"],
                    photo_url=(
                        f"/api/media/contacts/{row['sender_contact_id']}/photo"
                        if row["sender_has_photo"]
                        else None
                    ),
                )

            # Always provide thumbnail_url for images/videos - they're generated on-demand
            mime_type = row["mime_type"] or ""
            can_thumbnail = mime_type.startswith("image/") or mime_type.startswith("video/")
            
            items.append(
                MediaItem(
                    id=row["id"],
                    filename=row["original_filename"],
                    mime_type=row["mime_type"],
                    size_bytes=row["size_bytes"],
                    width=row["width"],
                    height=row["height"],
                    duration_ms=row["duration_ms"],
                    is_video=is_video,
                    thumbnail_url=(
                        f"/api/media/attachments/{row['id']}/thumbnail"
                        if can_thumbnail
                        else None
                    ),
                    media_url=f"/api/media/attachments/{row['id']}",
                    timestamp=row["timestamp"],
                    platform=row["platform"],
                    message_id=row["message_id"],
                    conversation_id=row["conversation_id"],
                    conversation_name=row["conversation_name"],
                    is_group=bool(row["is_group"]),
                    contact=contact,
                    sender=sender,
                    is_from_me=bool(row["is_from_me"]),
                )
            )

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
        # Total count
        total = conn.execute(
            """
            SELECT COUNT(*) as count 
            FROM attachments a
            JOIN messages m ON a.message_id = m.id
            WHERE a.is_missing = FALSE
              AND (a.mime_type LIKE 'image/%' OR a.mime_type LIKE 'video/%')
        """
        ).fetchone()["count"]

        # By platform
        platform_rows = conn.execute(
            """
            SELECT m.platform, COUNT(*) as count
            FROM attachments a
            JOIN messages m ON a.message_id = m.id
            WHERE a.is_missing = FALSE
              AND (a.mime_type LIKE 'image/%' OR a.mime_type LIKE 'video/%')
            GROUP BY m.platform
        """
        ).fetchall()
        by_platform = {row["platform"]: row["count"] for row in platform_rows}

        # By type
        type_rows = conn.execute(
            """
            SELECT 
                CASE 
                    WHEN a.mime_type LIKE 'image/%' THEN 'photo'
                    WHEN a.mime_type LIKE 'video/%' THEN 'video'
                END as media_type,
                COUNT(*) as count
            FROM attachments a
            WHERE a.is_missing = FALSE
              AND (a.mime_type LIKE 'image/%' OR a.mime_type LIKE 'video/%')
            GROUP BY media_type
        """
        ).fetchall()
        by_type = {row["media_type"]: row["count"] for row in type_rows}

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
        row = conn.execute(
            """
            SELECT 
                a.id,
                a.original_filename,
                a.mime_type,
                a.size_bytes,
                a.width,
                a.height,
                a.duration_ms,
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
                COALESCE(
                    NULLIF(sender_ct.display_name, ''), sender_ci.display_name, sender_ci.identity_value
                ) as sender_display_name,
                sender_ct.photo_data IS NOT NULL as sender_has_photo
            FROM attachments a
            JOIN messages m ON a.message_id = m.id
            JOIN conversations c ON m.conversation_id = c.id
            LEFT JOIN contacts ct ON c.contact_id = ct.id
            LEFT JOIN contact_identities sender_ci ON m.sender_identity_id = sender_ci.id
            LEFT JOIN contacts sender_ct ON sender_ci.contact_id = sender_ct.id
            WHERE a.id = ?
        """,
            (attachment_id,),
        ).fetchone()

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

        is_video = (row["mime_type"] or "").startswith("video/")

        contact = None
        if row["contact_id"]:
            contact = ContactInfo(
                id=row["contact_id"],
                display_name=row["contact_display_name"],
                photo_url=(
                    f"/api/media/contacts/{row['contact_id']}/photo"
                    if row["has_photo"]
                    else None
                ),
            )

        # Sender info (who actually sent this message - useful for groups)
        sender = None
        if row["sender_contact_id"] and row["sender_display_name"]:
            sender = SenderInfo(
                id=row["sender_contact_id"],
                display_name=row["sender_display_name"],
                photo_url=(
                    f"/api/media/contacts/{row['sender_contact_id']}/photo"
                    if row["sender_has_photo"]
                    else None
                ),
            )

        # Always provide thumbnail_url for images/videos - they're generated on-demand
        detail_mime_type = row["mime_type"] or ""
        can_thumbnail = detail_mime_type.startswith("image/") or detail_mime_type.startswith("video/")
        
        return MediaDetailResponse(
            id=row["id"],
            filename=row["original_filename"],
            mime_type=row["mime_type"],
            size_bytes=row["size_bytes"],
            width=row["width"],
            height=row["height"],
            duration_ms=row["duration_ms"],
            is_video=is_video,
            thumbnail_url=(
                f"/api/media/attachments/{row['id']}/thumbnail"
                if can_thumbnail
                else None
            ),
            media_url=f"/api/media/attachments/{row['id']}",
            timestamp=row["timestamp"],
            platform=row["platform"],
            message_id=row["message_id"],
            conversation_id=row["conversation_id"],
            conversation_name=row["conversation_name"],
            is_group=bool(row["is_group"]),
            contact=contact,
            sender=sender,
            is_from_me=bool(row["is_from_me"]),
            message_context=message_context,
        )
