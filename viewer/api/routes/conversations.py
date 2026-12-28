"""Conversation endpoints using the new database infrastructure."""

from typing import Optional, List, Dict, Tuple
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from viewer.db import get_connection
from viewer.api.utils.http import in_clause, like_contains, split_list

router = APIRouter()


# =============================================================================
# RESPONSE MODELS
# =============================================================================


class MessagePreview(BaseModel):
    """Preview of a message for conversation list."""

    preview: str
    timestamp: datetime
    is_from_me: bool


class PlatformConversation(BaseModel):
    """A single platform conversation within a grouped contact."""

    id: str
    platform: str
    identity_value: Optional[str] = None
    message_count: int = 0


class ParticipantInfo(BaseModel):
    """Participant information for group chats."""

    contact_id: Optional[str] = None
    display_name: str
    photo_url: Optional[str] = None


class SourceIdentityInfo(BaseModel):
    """Information about the source identity (me) in this conversation."""

    identity_id: str
    identity_value: str
    display_name: Optional[str] = None


class ConversationListItem(BaseModel):
    """Conversation item for list view."""

    id: str
    type: str  # "direct" or "group"
    platform: str
    platforms: List[str] = []  # All platforms (for grouped contacts)

    # For direct conversations
    contact_id: Optional[str] = None
    contact_name: Optional[str] = None
    contact_photo_url: Optional[str] = None
    identity_value: Optional[str] = None

    # For grouped direct conversations (multiple platforms for same contact)
    platform_conversations: List[PlatformConversation] = []

    # For group conversations
    group_name: Optional[str] = None
    group_photo_url: Optional[str] = None  # Custom group chat photo
    participants: List[str] = []  # Legacy: simple list of names
    participant_details: List[ParticipantInfo] = []  # New: detailed participant info

    # Source identity (me) in this conversation
    source_identity: Optional[SourceIdentityInfo] = None

    last_message: Optional[MessagePreview] = None
    message_count: int = 0


class ConversationListResponse(BaseModel):
    """Response for conversation list."""

    items: List[ConversationListItem]
    total: int
    offset: int


class ConversationDetail(ConversationListItem):
    """Full conversation details."""

    first_message_at: Optional[datetime] = None
    last_message_at: Optional[datetime] = None


# =============================================================================
# SQL HELPER FUNCTIONS
# =============================================================================


def _build_grouped_conversations_query(
    platforms: List[str],
    type_filter: Optional[str],
    contact_id_filter: Optional[str],
    search: Optional[str],
    sort: str,
) -> Tuple[str, List]:
    """Build SQL query for grouped conversation listing using CTEs.

    Returns the SQL query and parameters for fetching grouped conversations.
    Direct conversations are grouped by contact_id, group conversations are returned as-is.
    """
    params: List = []

    # Build filter conditions for the base conversation query
    conv_where_clauses = ["1=1"]

    if platforms:
        conv_where_clauses.append(in_clause("c.platform", platforms))
        params.extend(platforms)

    if search:
        # Search filter - applied to conversations matching name, id, or participant info
        conv_where_clauses.append(
            """(
            c.name LIKE ? ESCAPE '\\'
            OR EXISTS (
                SELECT 1 FROM conversation_participants cp_s
                JOIN contact_identities ci_s ON cp_s.identity_id = ci_s.id
                JOIN contacts ct_s ON ci_s.contact_id = ct_s.id
                WHERE cp_s.conversation_id = c.id 
                AND ct_s.is_me = 0
                AND (
                    ct_s.display_name LIKE ? ESCAPE '\\'
                    OR ci_s.display_name LIKE ? ESCAPE '\\'
                    OR ci_s.identity_value LIKE ? ESCAPE '\\'
                )
            )
        )"""
        )
        search_pattern = like_contains(search)
        params.extend([search_pattern] * 4)

    if contact_id_filter:
        conv_where_clauses.append(
            """EXISTS (
            SELECT 1 FROM conversation_participants cp_c
            JOIN contact_identities ci_c ON cp_c.identity_id = ci_c.id
            WHERE cp_c.conversation_id = c.id AND ci_c.contact_id = ?
        )"""
        )
        params.append(contact_id_filter)

    conv_where_sql = " AND ".join(conv_where_clauses)

    # Build sort expression - use column position for UNION compatibility
    if sort == "recent":
        sort_expr = "last_message_at DESC NULLS LAST"
    elif sort == "oldest":
        sort_expr = "first_message_at ASC NULLS LAST"
    elif sort == "alphabetical":
        sort_expr = "sort_name COLLATE NOCASE ASC"
    elif sort == "message_count":
        sort_expr = "total_messages DESC"
    else:
        sort_expr = "last_message_at DESC NULLS LAST"

    # Type filter determines which CTEs to include in final result
    include_direct = type_filter != "group"
    include_groups = type_filter != "direct"

    # Build the CTE query
    query = f"""
    WITH 
    -- Get filtered conversations first
    filtered_conversations AS (
        SELECT c.* 
        FROM conversations c
        WHERE {conv_where_sql}
    ),
    -- Map direct conversations to their other-party contact
    direct_conv_contacts AS (
        SELECT 
            c.id as conversation_id,
            c.platform,
            c.message_count,
            c.first_message_at,
            c.last_message_at,
            c.last_message_preview,
            c.last_message_is_from_me,
            ci.contact_id as other_contact_id,
            ci.identity_value,
            COALESCE(NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value)
                as contact_display_name,
            ct.photo_data IS NOT NULL as contact_has_photo,
            ROW_NUMBER() OVER (
                PARTITION BY c.id 
                ORDER BY 
                    CASE WHEN ci.identity_value = 'unknown' THEN 1 ELSE 0 END,
                    ct.message_count DESC,
                    ci.id
            ) as participant_rank
        FROM filtered_conversations c
        JOIN conversation_participants cp ON c.id = cp.conversation_id
        JOIN contact_identities ci ON cp.identity_id = ci.id
        JOIN contacts ct ON ci.contact_id = ct.id
        WHERE c.is_group = 0 
          AND ct.is_me = 0 
          AND ci.identity_value != 'unknown'
    ),
    -- Keep only the best participant per conversation, and rank each
    -- contact's conversations by recency
    direct_with_contact AS (
        SELECT *,
            ROW_NUMBER() OVER (
                PARTITION BY other_contact_id
                ORDER BY last_message_at DESC NULLS LAST, conversation_id
            ) as recency
        FROM direct_conv_contacts WHERE participant_rank = 1
    ),
    -- Group direct conversations by contact
    grouped_direct AS (
        SELECT 
            other_contact_id as contact_id,
            -- The conversation with the most recent message is the primary one
            MAX(CASE WHEN recency = 1 THEN conversation_id END) as primary_conversation_id,
            MAX(CASE WHEN recency = 1 THEN platform END) as primary_platform,
            MAX(CASE WHEN recency = 1 THEN contact_display_name END) as contact_name,
            contact_has_photo,
            SUM(message_count) as total_messages,
            MIN(first_message_at) as first_message_at,
            MAX(last_message_at) as last_message_at,
            GROUP_CONCAT(DISTINCT platform) as platforms,
            GROUP_CONCAT(conversation_id) as conversation_ids,
            MAX(CASE WHEN recency = 1 THEN last_message_preview END) as last_message_preview,
            MAX(CASE WHEN recency = 1 THEN last_message_is_from_me END)
                as last_message_is_from_me,
            MAX(CASE WHEN recency = 1 THEN identity_value END) as primary_identity_value
        FROM direct_with_contact
        GROUP BY other_contact_id
    ),
    -- Get group conversations (is_group = 1)
    group_conversations AS (
        SELECT 
            c.id,
            c.name as group_name,
            c.platform,
            c.message_count as total_messages,
            c.first_message_at,
            c.last_message_at,
            c.last_message_preview,
            c.last_message_is_from_me,
            c.photo_data IS NOT NULL as has_photo
        FROM filtered_conversations c
        WHERE c.is_group = 1
    ),
    -- Direct conversations without a linked contact (edge case)
    orphan_direct AS (
        SELECT 
            c.id,
            c.platform,
            c.message_count as total_messages,
            c.first_message_at,
            c.last_message_at,
            c.last_message_preview,
            c.last_message_is_from_me
        FROM filtered_conversations c
        WHERE c.is_group = 0
          AND NOT EXISTS (
              SELECT 1 FROM direct_with_contact dwc 
              WHERE dwc.conversation_id = c.id
          )
    )
    """

    # Build final SELECT with UNION
    selects = []

    if include_direct:
        selects.append(
            """
        SELECT 
            'direct' as item_type,
            contact_id,
            primary_conversation_id as id,
            contact_name,
            contact_has_photo,
            total_messages,
            first_message_at,
            last_message_at,
            platforms,
            primary_platform,
            conversation_ids,
            last_message_preview,
            last_message_is_from_me,
            primary_identity_value as identity_value,
            NULL as group_name,
            0 as group_has_photo,
            contact_name as sort_name
        FROM grouped_direct
        """
        )

        # Include orphan direct conversations
        selects.append(
            """
        SELECT 
            'orphan_direct' as item_type,
            NULL as contact_id,
            id,
            NULL as contact_name,
            0 as contact_has_photo,
            total_messages,
            first_message_at,
            last_message_at,
            platform as platforms,
            platform as primary_platform,
            id as conversation_ids,
            last_message_preview,
            last_message_is_from_me,
            NULL as identity_value,
            NULL as group_name,
            0 as group_has_photo,
            id as sort_name
        FROM orphan_direct
        """
        )

    if include_groups:
        selects.append(
            """
        SELECT 
            'group' as item_type,
            NULL as contact_id,
            id,
            NULL as contact_name,
            0 as contact_has_photo,
            total_messages,
            first_message_at,
            last_message_at,
            platform as platforms,
            platform as primary_platform,
            id as conversation_ids,
            last_message_preview,
            last_message_is_from_me,
            NULL as identity_value,
            group_name,
            has_photo as group_has_photo,
            COALESCE(group_name, id) as sort_name
        FROM group_conversations
        """
        )

    if not selects:
        # Edge case: both types filtered out
        selects.append("SELECT NULL WHERE 0")

    query += " UNION ALL ".join(selects)
    query += f" ORDER BY {sort_expr}, id"

    return query, params


def _batch_fetch_platform_conversations(
    conn, contact_ids: List[str]
) -> Dict[str, List[PlatformConversation]]:
    """Fetch platform conversation details for multiple contacts in one query."""
    if not contact_ids:
        return {}

    placeholders = ",".join("?" * len(contact_ids))

    rows = conn.execute(
        f"""SELECT 
                ci.contact_id,
                c.id as conversation_id,
                c.platform,
                c.message_count,
                ci.identity_value,
                c.last_message_at
            FROM conversations c
            JOIN conversation_participants cp ON c.id = cp.conversation_id
            JOIN contact_identities ci ON cp.identity_id = ci.id
            JOIN contacts ct ON ci.contact_id = ct.id
            WHERE ci.contact_id IN ({placeholders})
              AND c.is_group = 0
              AND ct.is_me = 0
              AND ci.identity_value != 'unknown'
            ORDER BY ci.contact_id, c.last_message_at DESC, c.id, ci.id""",
        contact_ids,
    ).fetchall()

    # Group by contact and aggregate by (platform, identity)
    result: Dict[str, List[PlatformConversation]] = {}

    for contact_id in contact_ids:
        result[contact_id] = []

    # Aggregate by (contact_id, platform, identity_value)
    platform_identity_map: Dict[Tuple[str, str, str], dict] = {}

    counted = set()

    for row in rows:
        contact_id = row["contact_id"]
        # A contact can be in one conversation with two identities
        if (contact_id, row["conversation_id"]) in counted:
            continue
        counted.add((contact_id, row["conversation_id"]))
        platform = row["platform"]
        identity = row["identity_value"]
        key = (contact_id, platform, identity)

        msg_count = row["message_count"] or 0

        if key in platform_identity_map:
            platform_identity_map[key]["message_count"] += msg_count
            if msg_count > platform_identity_map[key]["max_count"]:
                platform_identity_map[key]["id"] = row["conversation_id"]
                platform_identity_map[key]["max_count"] = msg_count
        else:
            platform_identity_map[key] = {
                "contact_id": contact_id,
                "id": row["conversation_id"],
                "platform": platform,
                "identity_value": identity,
                "message_count": msg_count,
                "max_count": msg_count,
            }

    # Build result lists
    for key, data in platform_identity_map.items():
        contact_id = data["contact_id"]
        result[contact_id].append(
            PlatformConversation(
                id=data["id"],
                platform=data["platform"],
                identity_value=data["identity_value"],
                message_count=data["message_count"],
            )
        )

    # Sort each contact's platforms by message count
    for contact_id in result:
        result[contact_id].sort(key=lambda x: x.message_count, reverse=True)

    return result


def _batch_fetch_group_participants(
    conn, conversation_ids: List[str]
) -> Dict[str, Tuple[List[str], List[ParticipantInfo]]]:
    """Fetch participant details for multiple group conversations in one query."""
    if not conversation_ids:
        return {}

    placeholders = ",".join("?" * len(conversation_ids))

    rows = conn.execute(
        f"""SELECT 
                cp.conversation_id,
                ci.contact_id,
                COALESCE(NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value) as name,
                ct.photo_data IS NOT NULL as has_photo,
                ct.is_me
            FROM conversation_participants cp
            JOIN contact_identities ci ON cp.identity_id = ci.id
            LEFT JOIN contacts ct ON ci.contact_id = ct.id
            WHERE cp.conversation_id IN ({placeholders})
              AND ci.identity_value != 'unknown'
            ORDER BY cp.conversation_id""",
        conversation_ids,
    ).fetchall()

    result: Dict[str, Tuple[List[str], List[ParticipantInfo]]] = {}

    for conv_id in conversation_ids:
        result[conv_id] = ([], [])

    for row in rows:
        conv_id = row["conversation_id"]
        name = row["name"]
        if name and not row["is_me"]:
            result[conv_id][0].append(name)
            result[conv_id][1].append(
                ParticipantInfo(
                    contact_id=row["contact_id"],
                    display_name=name,
                    photo_url=(
                        f"/api/media/contacts/{row['contact_id']}/photo"
                        if row["has_photo"]
                        else None
                    ),
                )
            )

    return result


def _batch_fetch_source_identities(
    conn, conversation_ids: List[str]
) -> Dict[str, SourceIdentityInfo]:
    """Fetch source identity (my identity) for multiple conversations in one query."""
    if not conversation_ids:
        return {}

    placeholders = ",".join("?" * len(conversation_ids))

    rows = conn.execute(
        f"""SELECT 
                cp.conversation_id,
                ci.id as identity_id,
                ci.identity_value,
                ci.display_name
            FROM conversation_participants cp
            JOIN contact_identities ci ON cp.identity_id = ci.id
            JOIN contacts ct ON ci.contact_id = ct.id
            WHERE cp.conversation_id IN ({placeholders})
              AND ct.is_me = 1""",
        conversation_ids,
    ).fetchall()

    result: Dict[str, SourceIdentityInfo] = {}

    for row in rows:
        result[row["conversation_id"]] = SourceIdentityInfo(
            identity_id=row["identity_id"],
            identity_value=row["identity_value"],
            display_name=row["display_name"],
        )

    return result


def _parse_timestamp(timestamp) -> Optional[datetime]:
    """Parse a timestamp from database format to datetime."""
    if not timestamp:
        return None
    if isinstance(timestamp, str):
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return timestamp


# =============================================================================
# ENDPOINTS
# =============================================================================


@router.get("/api/conversations", response_model=ConversationListResponse)
def list_conversations(
    platform: Optional[str] = Query(None, description="Filter by platforms (comma-separated)"),
    type: Optional[str] = Query(
        None, pattern="^(direct|group)$", description="Filter by conversation type"
    ),
    contact_id: Optional[str] = Query(None, description="Filter by contact ID"),
    search: Optional[str] = Query(None, description="Search in conversation names"),
    sort: str = Query(
        "recent",
        pattern="^(recent|oldest|alphabetical|message_count)$",
        description="Sort order",
    ),
    group_by_contact: bool = Query(
        True, description="Group direct conversations by contact"
    ),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    limit: int = Query(50, ge=1, le=100, description="Results per page"),
):
    """List conversations with filtering and pagination.

    When group_by_contact=True (default), direct conversations with the same
    contact are grouped together into a single item with platform_conversations
    showing each platform's conversation.
    """

    with get_connection() as conn:
        if group_by_contact:
            # Use optimized SQL-based grouping
            return _list_conversations_grouped(
                conn, split_list(platform), type, contact_id, search, sort, offset, limit
            )
        else:
            # Use ungrouped listing with batch fetching
            return _list_conversations_ungrouped(
                conn, split_list(platform), type, contact_id, search, sort, offset, limit
            )


def _list_conversations_grouped(
    conn,
    platforms: List[str],
    type_filter: Optional[str],
    contact_id_filter: Optional[str],
    search: Optional[str],
    sort: str,
    offset: int,
    limit: int,
) -> ConversationListResponse:
    """List conversations with SQL-based grouping by contact."""

    # Build and execute the grouped query
    query, params = _build_grouped_conversations_query(
        platforms, type_filter, contact_id_filter, search, sort
    )

    rows = conn.execute(query, params).fetchall()

    # Get total count before pagination
    total = len(rows)

    # Apply pagination
    paginated_rows = rows[offset : offset + limit]

    if not paginated_rows:
        return ConversationListResponse(items=[], total=total, offset=offset)

    # Collect IDs for batch fetching
    contact_ids = []
    group_conv_ids = []
    all_conv_ids = []

    for row in paginated_rows:
        if row["item_type"] == "direct" and row["contact_id"]:
            contact_ids.append(row["contact_id"])
        if row["item_type"] == "group":
            group_conv_ids.append(row["id"])

        # Parse conversation_ids for all items
        conv_ids_str = row["conversation_ids"] or row["id"]
        if conv_ids_str:
            all_conv_ids.extend(conv_ids_str.split(","))

    # Batch fetch supplementary data
    platform_convs_by_contact = _batch_fetch_platform_conversations(conn, contact_ids)
    group_participants = _batch_fetch_group_participants(conn, group_conv_ids)
    source_identities = _batch_fetch_source_identities(conn, all_conv_ids)

    # Build response items
    items = []

    for row in paginated_rows:
        item_type = row["item_type"]
        primary_id = row["id"]

        # Parse last message
        last_message = None
        if row["last_message_preview"] and row["last_message_at"]:
            timestamp = _parse_timestamp(row["last_message_at"])
            if timestamp:
                preview_text = row["last_message_preview"] or ""
                if len(preview_text) > 100:
                    preview_text = preview_text[:100] + "..."
                last_message = MessagePreview(
                    preview=preview_text,
                    timestamp=timestamp,
                    is_from_me=bool(row["last_message_is_from_me"]),
                )

        # Get source identity from the primary conversation
        source_identity = source_identities.get(primary_id)

        if item_type == "direct":
            contact_id = row["contact_id"]
            platforms = (row["platforms"] or "").split(",") if row["platforms"] else []
            platform_conversations = platform_convs_by_contact.get(contact_id, [])

            # Get identity value from platform conversations or row
            identity_value = row["identity_value"]
            if not identity_value and platform_conversations:
                identity_value = platform_conversations[0].identity_value

            items.append(
                ConversationListItem(
                    id=primary_id,
                    type="direct",
                    platform=row["primary_platform"],
                    platforms=platforms,
                    contact_id=contact_id,
                    contact_name=row["contact_name"],
                    contact_photo_url=(
                        f"/api/media/contacts/{contact_id}/photo"
                        if row["contact_has_photo"]
                        else None
                    ),
                    identity_value=identity_value,
                    platform_conversations=platform_conversations,
                    source_identity=source_identity,
                    last_message=last_message,
                    message_count=row["total_messages"] or 0,
                )
            )

        elif item_type == "orphan_direct":
            platforms = (row["platforms"] or "").split(",") if row["platforms"] else []

            items.append(
                ConversationListItem(
                    id=primary_id,
                    type="direct",
                    platform=platforms[0] if platforms else "",
                    platforms=platforms,
                    identity_value=row["identity_value"],
                    platform_conversations=[
                        PlatformConversation(
                            id=primary_id,
                            platform=platforms[0] if platforms else "",
                            identity_value=row["identity_value"],
                            message_count=row["total_messages"] or 0,
                        )
                    ],
                    source_identity=source_identity,
                    last_message=last_message,
                    message_count=row["total_messages"] or 0,
                )
            )

        elif item_type == "group":
            participants, participant_details = group_participants.get(
                primary_id, ([], [])
            )

            items.append(
                ConversationListItem(
                    id=primary_id,
                    type="group",
                    platform=row["platforms"] or "",
                    platforms=[row["platforms"]] if row["platforms"] else [],
                    group_name=row["group_name"],
                    group_photo_url=(
                        f"/api/media/conversations/{primary_id}/photo"
                        if row["group_has_photo"]
                        else None
                    ),
                    participants=participants[:20],  # Limit for display
                    participant_details=participant_details[:20],
                    source_identity=source_identity,
                    last_message=last_message,
                    message_count=row["total_messages"] or 0,
                )
            )

    return ConversationListResponse(items=items, total=total, offset=offset)


def _list_conversations_ungrouped(
    conn,
    platforms: List[str],
    type_filter: Optional[str],
    contact_id_filter: Optional[str],
    search: Optional[str],
    sort: str,
    offset: int,
    limit: int,
) -> ConversationListResponse:
    """List conversations without grouping, using batch fetching for efficiency."""

    # Build where clauses
    where_clauses = ["1=1"]
    params: list = []

    if platforms:
        where_clauses.append(in_clause("c.platform", platforms))
        params.extend(platforms)

    if type_filter == "group":
        where_clauses.append("c.is_group = 1")
    elif type_filter == "direct":
        where_clauses.append("c.is_group = 0")

    if contact_id_filter:
        where_clauses.append(
            """EXISTS (
            SELECT 1 FROM conversation_participants cp
            JOIN contact_identities ci ON cp.identity_id = ci.id
            WHERE cp.conversation_id = c.id AND ci.contact_id = ?
        )"""
        )
        params.append(contact_id_filter)

    if search:
        where_clauses.append(
            """(
            c.name LIKE ? ESCAPE '\\'
            OR EXISTS (
                SELECT 1 FROM conversation_participants cp
                JOIN contact_identities ci ON cp.identity_id = ci.id
                JOIN contacts ct ON ci.contact_id = ct.id
                WHERE cp.conversation_id = c.id 
                AND ct.is_me = 0
                AND (
                    ct.display_name LIKE ? ESCAPE '\\'
                    OR ci.display_name LIKE ? ESCAPE '\\'
                    OR ci.identity_value LIKE ? ESCAPE '\\'
                )
            )
        )"""
        )
        search_pattern = like_contains(search)
        params.extend([search_pattern] * 4)

    where_sql = " AND ".join(where_clauses)

    # Sorting
    if sort == "recent":
        order_sql = "c.last_message_at DESC NULLS LAST"
    elif sort == "oldest":
        order_sql = "c.first_message_at ASC NULLS LAST"
    elif sort == "alphabetical":
        order_sql = """COALESCE(
            c.name, (SELECT display_name FROM contacts WHERE id = c.contact_id), c.id
        ) COLLATE NOCASE ASC"""
    elif sort == "message_count":
        order_sql = "c.message_count DESC"
    else:
        order_sql = "c.last_message_at DESC NULLS LAST"

    # Get total count
    count_row = conn.execute(
        f"SELECT COUNT(*) as cnt FROM conversations c WHERE {where_sql}", params
    ).fetchone()
    total = count_row["cnt"] if count_row else 0

    # Get paginated rows
    rows = conn.execute(
        f"""SELECT c.* FROM conversations c 
            WHERE {where_sql}
            ORDER BY {order_sql}, c.id
            LIMIT ? OFFSET ?""",
        params + [limit, offset],
    ).fetchall()

    if not rows:
        return ConversationListResponse(items=[], total=total, offset=offset)

    # Batch fetch participant data for all conversations
    conv_ids = [row["id"] for row in rows]

    # Fetch participant info in batch
    participants_data = _batch_fetch_conversation_participants(conn, conv_ids)
    source_identities = _batch_fetch_source_identities(conn, conv_ids)

    # Build items
    items = []
    for row in rows:
        conv_id = row["id"]
        participant_info = participants_data.get(conv_id, {})

        is_group = bool(row["is_group"])
        message_count = row["message_count"] or 0

        # Parse last message
        last_message = None
        if row["last_message_preview"] and row["last_message_at"]:
            timestamp = _parse_timestamp(row["last_message_at"])
            if timestamp:
                last_message = MessagePreview(
                    preview=row["last_message_preview"],
                    timestamp=timestamp,
                    is_from_me=bool(row["last_message_is_from_me"]),
                )

        source_identity = source_identities.get(conv_id)

        if not is_group:
            # Direct conversation
            contact_id = participant_info.get("contact_id")
            contact_name = participant_info.get("display_name")
            has_photo = participant_info.get("has_photo", False)
            identity_value = participant_info.get("identity_value")

            items.append(
                ConversationListItem(
                    id=conv_id,
                    type="direct",
                    platform=row["platform"],
                    platforms=[row["platform"]],
                    contact_id=contact_id,
                    contact_name=contact_name,
                    contact_photo_url=(
                        f"/api/media/contacts/{contact_id}/photo"
                        if contact_id and has_photo
                        else None
                    ),
                    identity_value=identity_value,
                    platform_conversations=[
                        PlatformConversation(
                            id=conv_id,
                            platform=row["platform"],
                            identity_value=identity_value,
                            message_count=message_count,
                        )
                    ],
                    source_identity=source_identity,
                    last_message=last_message,
                    message_count=message_count,
                )
            )
        else:
            # Group conversation
            participants = participant_info.get("participants", [])
            participant_details = participant_info.get("participant_details", [])

            group_photo_url = None
            if row["photo_data"]:
                group_photo_url = f"/api/media/conversations/{conv_id}/photo"

            items.append(
                ConversationListItem(
                    id=conv_id,
                    type="group",
                    platform=row["platform"],
                    platforms=[row["platform"]],
                    group_name=row["name"],
                    group_photo_url=group_photo_url,
                    participants=participants[:20],
                    participant_details=participant_details[:20],
                    source_identity=source_identity,
                    last_message=last_message,
                    message_count=message_count,
                )
            )

    return ConversationListResponse(items=items, total=total, offset=offset)


def _batch_fetch_conversation_participants(
    conn, conversation_ids: List[str]
) -> Dict[str, dict]:
    """Fetch participant data for multiple conversations in one query.

    Returns a dict mapping conversation_id to participant info.
    For direct conversations: contact_id, display_name, has_photo, identity_value
    For group conversations: participants list, participant_details list
    """
    if not conversation_ids:
        return {}

    placeholders = ",".join("?" * len(conversation_ids))

    # Get all participant data in one query
    rows = conn.execute(
        f"""SELECT 
                cp.conversation_id,
                ci.contact_id,
                COALESCE(NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value) as display_name,
                ct.photo_data IS NOT NULL as has_photo,
                ci.identity_value,
                ct.is_me,
                ct.message_count as contact_message_count,
                c.is_group
            FROM conversation_participants cp
            JOIN contact_identities ci ON cp.identity_id = ci.id
            LEFT JOIN contacts ct ON ci.contact_id = ct.id
            JOIN conversations c ON cp.conversation_id = c.id
            WHERE cp.conversation_id IN ({placeholders})
            ORDER BY 
                cp.conversation_id,
                CASE WHEN ci.identity_value = 'unknown' THEN 1 ELSE 0 END,
                ct.message_count DESC""",
        conversation_ids,
    ).fetchall()

    # Group by conversation
    result: Dict[str, dict] = {}

    for conv_id in conversation_ids:
        result[conv_id] = {}

    for row in rows:
        conv_id = row["conversation_id"]
        is_me = row["is_me"]
        is_group = row["is_group"]

        if is_group:
            # Group conversation - collect all non-me participants
            if "participants" not in result[conv_id]:
                result[conv_id]["participants"] = []
                result[conv_id]["participant_details"] = []

            if not is_me and row["identity_value"] != "unknown" and row["display_name"]:
                result[conv_id]["participants"].append(row["display_name"])
                result[conv_id]["participant_details"].append(
                    ParticipantInfo(
                        contact_id=row["contact_id"],
                        display_name=row["display_name"],
                        photo_url=(
                            f"/api/media/contacts/{row['contact_id']}/photo"
                            if row["has_photo"]
                            else None
                        ),
                    )
                )
        else:
            # Direct conversation - get the other party (not me)
            if not is_me and "contact_id" not in result[conv_id]:
                result[conv_id]["contact_id"] = row["contact_id"]
                result[conv_id]["display_name"] = row["display_name"]
                result[conv_id]["has_photo"] = row["has_photo"]
                result[conv_id]["identity_value"] = row["identity_value"]

    return result


@router.get("/api/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: str):
    """Get conversation details."""

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()

        if not row:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "CONVERSATION_NOT_FOUND",
                        "message": f"Conversation {conversation_id} not found",
                        "details": {},
                    }
                },
            )

        is_group = bool(row["is_group"])
        message_count = row["message_count"] or 0

        # Parse last message
        last_message = None
        if row["last_message_preview"] and row["last_message_at"]:
            timestamp = _parse_timestamp(row["last_message_at"])
            if timestamp:
                last_message = MessagePreview(
                    preview=row["last_message_preview"],
                    timestamp=timestamp,
                    is_from_me=bool(row["last_message_is_from_me"]),
                )

        # Get timestamps
        first_last = conn.execute(
            """SELECT MIN(timestamp) as first_ts, MAX(timestamp) as last_ts
               FROM messages WHERE conversation_id = ?""",
            (conversation_id,),
        ).fetchone()

        first_message_at = (
            _parse_timestamp(first_last["first_ts"]) if first_last else None
        )
        last_message_at = (
            _parse_timestamp(first_last["last_ts"]) if first_last else None
        )

        # Get source identity
        source_identities = _batch_fetch_source_identities(conn, [conversation_id])
        source_identity = source_identities.get(conversation_id)

        if not is_group:
            # Direct conversation - get contact info and platform conversations
            participant_data = _batch_fetch_conversation_participants(
                conn, [conversation_id]
            )
            participant_info = participant_data.get(conversation_id, {})

            contact_id = participant_info.get("contact_id")
            contact_name = participant_info.get("display_name")
            has_photo = participant_info.get("has_photo", False)
            identity_value = participant_info.get("identity_value")

            platform_conversations = []
            platforms = [row["platform"]]

            if contact_id:
                # Get all platform conversations for this contact
                platform_convs_by_contact = _batch_fetch_platform_conversations(
                    conn, [contact_id]
                )
                platform_conversations = platform_convs_by_contact.get(contact_id, [])

                # Extract unique platforms
                platforms = sorted({pc.platform for pc in platform_conversations}) or [
                    row["platform"]
                ]

                # Update message count to sum across all platforms
                message_count = sum(pc.message_count for pc in platform_conversations)
            else:
                platform_conversations = [
                    PlatformConversation(
                        id=conversation_id,
                        platform=row["platform"],
                        identity_value=identity_value,
                        message_count=message_count,
                    )
                ]

            return ConversationDetail(
                id=conversation_id,
                type="direct",
                platform=row["platform"],
                platforms=platforms,
                contact_id=contact_id,
                contact_name=contact_name,
                contact_photo_url=(
                    f"/api/media/contacts/{contact_id}/photo"
                    if contact_id and has_photo
                    else None
                ),
                identity_value=identity_value,
                platform_conversations=platform_conversations,
                source_identity=source_identity,
                last_message=last_message,
                message_count=message_count,
                first_message_at=first_message_at,
                last_message_at=last_message_at,
            )
        else:
            # Group conversation
            group_participants = _batch_fetch_group_participants(
                conn, [conversation_id]
            )
            participants, participant_details = group_participants.get(
                conversation_id, ([], [])
            )

            group_photo_url = None
            if row["photo_data"]:
                group_photo_url = f"/api/media/conversations/{conversation_id}/photo"

            return ConversationDetail(
                id=conversation_id,
                type="group",
                platform=row["platform"],
                platforms=[row["platform"]],
                group_name=row["name"],
                group_photo_url=group_photo_url,
                participants=participants[:20],
                participant_details=participant_details[:20],
                source_identity=source_identity,
                last_message=last_message,
                message_count=message_count,
                first_message_at=first_message_at,
                last_message_at=last_message_at,
            )
