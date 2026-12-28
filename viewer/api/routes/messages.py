"""Message endpoints with cursor-based pagination."""

import sqlite3
from typing import Optional, List, Dict, Any
from datetime import datetime
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from viewer.db import get_connection
from viewer.api.utils.http import in_clause, like_contains
from viewer.api.utils.message_details import (
    AttachmentInfo,
    ReactionInfo,
    fetch_attachments,
    fetch_people,
    fetch_reactions,
    parse_metadata,
)
from viewer.api.utils.pagination import encode_cursor, decode_cursor

router = APIRouter()

SELECT_MESSAGES = """
    SELECT m.*, 
           ci.contact_id,
           COALESCE(NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value) as sender_name,
           COALESCE(ct.is_me, 0) as sender_is_me
    FROM messages m
    LEFT JOIN contact_identities ci ON m.sender_identity_id = ci.id
    LEFT JOIN contacts ct ON ci.contact_id = ct.id
"""


# =============================================================================
# RESPONSE MODELS
# =============================================================================

class SenderInfo(BaseModel):
    """Information about a message sender."""
    identity_id: str
    contact_id: Optional[str] = None
    display_name: str
    is_me: bool


class MessageItem(BaseModel):
    """Message item for display."""
    id: str
    platform_id: Optional[str] = None
    platform: str
    timestamp: datetime
    type: str
    system_action: Optional[str] = None
    content: Optional[str] = None
    sender: SenderInfo
    attachments: List[AttachmentInfo] = []
    reactions: List[ReactionInfo] = []
    edited: bool = False
    raw_metadata: Optional[Dict[str, Any]] = None  # For frontend-specific display logic


class MessageListResponse(BaseModel):
    """Response for message list."""
    items: List[MessageItem]
    next_cursor: Optional[str] = None  # Continues in the requested direction
    has_more: bool = False
    # With around: continues with direction=newer
    newer_cursor: Optional[str] = None
    has_newer: bool = False


# =============================================================================
# ENDPOINTS
# =============================================================================

@router.get("/api/conversations/{conversation_id}/messages", response_model=MessageListResponse)
def list_messages(
    conversation_id: str,
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(50, ge=1, le=100, description="Results per page"),
    direction: str = Query("older", pattern="^(older|newer)$", description="Direction to paginate"),
    around: Optional[str] = Query(None, description="Center on specific message ID"),
    search: Optional[str] = Query(None, description="Filter by content"),
    include_contact_conversations: bool = Query(False, description="For iMessage, include messages from all conversations with the same contact"),
):
    """List messages in a conversation with cursor-based pagination.
    
    When include_contact_conversations=True and the conversation is iMessage,
    messages from all iMessage conversations with the same contact are combined.
    This allows viewing all messages with a contact regardless of whether they
    were sent to their email or phone number.
    """
    
    with get_connection() as conn:
        # Verify conversation exists
        conv = conn.execute(
            "SELECT id, platform, contact_id FROM conversations WHERE id = ?",
            (conversation_id,)
        ).fetchone()
        
        if not conv:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "CONVERSATION_NOT_FOUND",
                        "message": f"Conversation {conversation_id} not found",
                        "details": {}
                    }
                }
            )
        
        # Determine which conversation IDs to include
        conversation_ids = [conversation_id]
        
        # For iMessage, optionally include all conversations with the same contact
        if include_contact_conversations and conv['platform'] == 'imessage':
            # Get the contact_id - either from conversation or via participants
            contact_id = conv['contact_id']
            if not contact_id:
                # Look up contact_id through conversation_participants (exclude "me")
                participant = conn.execute(
                    """SELECT ci.contact_id
                       FROM conversation_participants cp
                       JOIN contact_identities ci ON cp.identity_id = ci.id
                       JOIN contacts c ON ci.contact_id = c.id
                       WHERE cp.conversation_id = ? AND c.is_me = 0
                       LIMIT 1""",
                    (conversation_id,)
                ).fetchone()
                if participant:
                    contact_id = participant['contact_id']
            
            if contact_id:
                # Get all iMessage conversation IDs for this contact
                contact_convs = conn.execute(
                    """SELECT DISTINCT c.id
                       FROM conversations c
                       JOIN conversation_participants cp ON c.id = cp.conversation_id
                       JOIN contact_identities ci ON cp.identity_id = ci.id
                       WHERE ci.contact_id = ? 
                         AND c.platform = 'imessage'
                         AND c.is_group = 0""",
                    (contact_id,)
                ).fetchall()
                # Keep the requested one even if its participants are unknown
                conversation_ids = list(
                    {conversation_id, *(row['id'] for row in contact_convs)}
                )
        
        where = f"""{in_clause('m.conversation_id', conversation_ids)}
                    AND m.message_type != 'reaction'"""
        
        if around:
            target = conn.execute(
                f"SELECT m.timestamp, m.id FROM messages m WHERE m.id = ? AND {where}",
                [around, *conversation_ids]
            ).fetchone()
            if target:
                position = [target['timestamp'], target['id']]
                half_limit = max(limit // 2, 1)
                
                # The target comes first, then what is older
                older = conn.execute(
                    f"""{SELECT_MESSAGES}
                        WHERE {where} AND (m.timestamp, m.id) <= (?, ?)
                        ORDER BY m.timestamp DESC, m.id DESC
                        LIMIT ?""",
                    [*conversation_ids, *position, half_limit + 1]
                ).fetchall()
                newer = conn.execute(
                    f"""{SELECT_MESSAGES}
                        WHERE {where} AND (m.timestamp, m.id) > (?, ?)
                        ORDER BY m.timestamp, m.id
                        LIMIT ?""",
                    [*conversation_ids, *position, half_limit + 1]
                ).fetchall()
                has_more = len(older) > half_limit
                has_newer = len(newer) > half_limit
                
                # Oldest first
                rows = older[:half_limit][::-1] + newer[:half_limit]
                return MessageListResponse(
                    items=_rows_to_message_items(conn, rows),
                    next_cursor=_cursor(rows[0]) if has_more else None,
                    has_more=has_more,
                    newer_cursor=_cursor(rows[-1]) if has_newer else None,
                    has_newer=has_newer,
                )
        
        params: list = list(conversation_ids)
        if cursor:
            comparison = "<" if direction == "older" else ">"
            where += f" AND (m.timestamp, m.id) {comparison} (?, ?)"
            params.extend(decode_cursor(cursor))
        
        if search:
            where += " AND m.text LIKE ? ESCAPE '\\'"
            params.append(like_contains(search))
        
        order = "DESC" if direction == "older" else "ASC"
        rows = conn.execute(
            f"""{SELECT_MESSAGES}
                WHERE {where}
                ORDER BY m.timestamp {order}, m.id {order}
                LIMIT ?""",
            [*params, limit + 1]
        ).fetchall()
        
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = _cursor(rows[-1]) if has_more else None
        
        # Newest first in both directions
        if direction == "newer":
            rows.reverse()
        
        return MessageListResponse(
            items=_rows_to_message_items(conn, rows),
            next_cursor=next_cursor,
            has_more=has_more,
        )


@router.get("/api/messages/{message_id}", response_model=MessageItem)
def get_message(message_id: str):
    """Get a single message by ID."""
    
    with get_connection() as conn:
        row = conn.execute(
            f"{SELECT_MESSAGES} WHERE m.id = ?",
            (message_id,)
        ).fetchone()
        
        if not row:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "MESSAGE_NOT_FOUND",
                        "message": f"Message {message_id} not found",
                        "details": {}
                    }
                }
            )
        
        return _rows_to_message_items(conn, [row])[0]


# =============================================================================
# HELPERS
# =============================================================================

def _cursor(row: sqlite3.Row) -> str:
    """Build the cursor for the position of a message."""
    return encode_cursor(row['timestamp'], row['id'])


def _rows_to_message_items(conn, rows: List[sqlite3.Row]) -> List[MessageItem]:
    """Convert rows of SELECT_MESSAGES to response items, in the same order."""
    message_ids = [row['id'] for row in rows]
    attachments = fetch_attachments(conn, message_ids)
    reactions = fetch_reactions(conn, rows)
    metadata = {row['id']: parse_metadata(row['raw_metadata']) for row in rows}
    
    # System messages name the person they are about by phone number or email
    targets = {
        (row['platform'], identifier)
        for row in rows
        if (identifier := (metadata[row['id']] or {}).get('target_identifier'))
    }
    for platform, identifier in targets:
        person = fetch_people(conn, platform, [identifier]).get(identifier)
        for row in rows:
            details = metadata[row['id']]
            if details and details.get('target_identifier') == identifier:
                details['target_name'] = person.name if person else identifier
    
    return [
        MessageItem(
            id=row['id'],
            platform_id=row['platform_id'],
            platform=row['platform'],
            timestamp=datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00')),
            type=row['message_type'],
            system_action=row['system_action'],
            content=row['text'],
            sender=SenderInfo(
                identity_id=row['sender_identity_id'] or "",
                contact_id=row['contact_id'],
                display_name=row['sender_name'] or "Unknown",
                is_me=bool(row['sender_is_me'] or row['is_from_me']),
            ),
            attachments=attachments.get(row['id'], []),
            reactions=reactions.get(row['id'], []),
            edited=bool((metadata[row['id']] or {}).get('edited')),
            raw_metadata=metadata[row['id']],
        )
        for row in rows
    ]
