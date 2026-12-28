"""Global search endpoint.

FTS5-based full-text search implementation for fast message search.
"""

import html
import re
from typing import Optional, List
from datetime import datetime
from fastapi import APIRouter, Query
from pydantic import BaseModel

from viewer.db import get_connection
from viewer.api.utils.http import date_bounds, in_clause, like_contains, split_list
from viewer.api.utils.pagination import encode_cursor, decode_cursor

router = APIRouter()


# =============================================================================
# RESPONSE MODELS
# =============================================================================

class SearchResult(BaseModel):
    """Search result item."""
    message_id: str
    conversation_id: str
    platform: str
    contact_id: Optional[str] = None
    contact_name: Optional[str] = None
    content: str
    timestamp: datetime
    highlight: str  # Content as HTML, with <mark> tags


class SearchResponse(BaseModel):
    """Response for search endpoint."""
    items: List[SearchResult]
    total: int
    next_cursor: Optional[str] = None


# =============================================================================
# HELPERS
# =============================================================================

def _split_terms(query: str) -> List[str]:
    """Split a query into words, keeping "quoted phrases" together."""
    return [phrase or word for phrase, word in re.findall(r'"([^"]+)"|([^\s"]+)', query)]


def _build_fts_query(terms: List[str]) -> Optional[str]:
    """
    Build an FTS5 query for messages with all of the terms, in any order.
    
    Returns None if a term has nothing the index knows, such as an emoji.
    """
    if not terms or not all(any(c.isalnum() for c in term) for term in terms):
        return None
    # The * also finds longer words, so that "birth" finds "birthday"
    return " ".join(f'"{term}"*' for term in terms)


def _highlight_text(text: str, terms: List[str]) -> str:
    """Escape text as HTML and add <mark> tags around the terms (case-insensitive)."""
    if not terms:
        return html.escape(text)
    
    pattern = "|".join(re.escape(term) for term in sorted(terms, key=len, reverse=True))
    parts = re.split(f"({pattern})", text, flags=re.IGNORECASE)
    # Every second part is a match
    return "".join(
        f"<mark>{html.escape(part)}</mark>" if i % 2 else html.escape(part)
        for i, part in enumerate(parts)
    )


# =============================================================================
# ENDPOINTS
# =============================================================================

@router.get("/api/search", response_model=SearchResponse)
def global_search(
    q: str = Query(..., min_length=1, description="Search query"),
    platform: Optional[str] = Query(None, description="Filter by platforms (comma-separated)"),
    contact_id: Optional[str] = Query(None, description="Filter by contact"),
    after: Optional[str] = Query(None, description="Only messages after this date (YYYY-MM-DD)"),
    before: Optional[str] = Query(None, description="Only messages before this date (YYYY-MM-DD)"),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(50, ge=1, le=100, description="Results per page"),
):
    """
    Search messages across all platforms.
    
    Finds messages with all of the words, or with a phrase given in quotes.
    """
    
    with get_connection() as conn:
        terms = _split_terms(q)
        fts_query = _build_fts_query(terms)
        
        where_clauses = ["m.message_type != 'reaction'"]
        params: list = []
        
        if fts_query:
            where_clauses.append(
                "m.rowid IN (SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?)"
            )
            params.append(fts_query)
        else:
            for term in terms or [q]:
                where_clauses.append("m.text LIKE ? ESCAPE '\\'")
                params.append(like_contains(term))
        
        platforms = split_list(platform)
        if platforms:
            where_clauses.append(in_clause("m.platform", platforms))
            params.extend(platforms)
        
        if contact_id:
            where_clauses.append("""EXISTS (
                SELECT 1 FROM conversation_participants cp
                JOIN contact_identities ci ON cp.identity_id = ci.id
                WHERE cp.conversation_id = m.conversation_id AND ci.contact_id = ?
            )""")
            params.append(contact_id)
        
        for operator, timestamp in date_bounds(after, before):
            where_clauses.append(f"m.timestamp {operator} ?")
            params.append(timestamp)
        
        total = conn.execute(
            f"SELECT COUNT(*) FROM messages m WHERE {' AND '.join(where_clauses)}", params
        ).fetchone()[0]
        
        if cursor:
            where_clauses.append("(m.timestamp, m.id) < (?, ?)")
            params.extend(decode_cursor(cursor))
        
        fetch_query = f"""
            SELECT m.id, m.conversation_id, m.platform, m.text, m.timestamp,
                   ci.contact_id,
                   COALESCE(NULLIF(ct.display_name, ''), ci.display_name, ci.identity_value)
                       as contact_name
            FROM messages m
            LEFT JOIN contact_identities ci ON m.sender_identity_id = ci.id
            LEFT JOIN contacts ct ON ci.contact_id = ct.id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY m.timestamp DESC, m.id DESC
            LIMIT ?
        """
        
        rows = conn.execute(fetch_query, [*params, limit + 1]).fetchall()
        
        has_more = len(rows) > limit
        rows = rows[:limit]
        
        # Build results with highlighting
        items = []
        for row in rows:
            content = row['text'] or ""
            highlight = _highlight_text(content, terms)
            
            timestamp = row['timestamp']
            if isinstance(timestamp, str):
                timestamp = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            
            items.append(SearchResult(
                message_id=row['id'],
                conversation_id=row['conversation_id'],
                platform=row['platform'],
                contact_id=row['contact_id'],
                contact_name=row['contact_name'],
                content=content,
                timestamp=timestamp,
                highlight=highlight,
            ))
        
        next_cursor = None
        if has_more and items:
            next_cursor = encode_cursor(rows[-1]['timestamp'], rows[-1]['id'])
        
        return SearchResponse(
            items=items,
            total=total,
            next_cursor=next_cursor,
        )
