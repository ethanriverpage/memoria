"""Statistics endpoint for dashboard data."""

from typing import Dict, Optional
from datetime import datetime
from fastapi import APIRouter, Response
from pydantic import BaseModel

from viewer.db import get_connection

router = APIRouter()


# =============================================================================
# RESPONSE MODELS
# =============================================================================

class PlatformStats(BaseModel):
    """Stats for a single platform."""
    messages: int
    contacts: int
    conversations: int


class TimelineStats(BaseModel):
    """Timeline statistics."""
    first_message: Optional[datetime] = None
    last_message: Optional[datetime] = None
    by_year: Dict[str, int] = {}


class StatsResponse(BaseModel):
    """Response for stats endpoint."""
    total_messages: int
    total_contacts: int
    total_conversations: int
    total_attachments: int
    by_platform: Dict[str, PlatformStats]
    media_by_platform: Dict[str, int]  # Photos and videos that belong to no message
    timeline: TimelineStats


# =============================================================================
# ENDPOINTS
# =============================================================================

@router.get("/api/stats", response_model=StatsResponse)
def get_stats(response: Response):
    """Get database statistics with platform breakdown."""
    response.headers["Cache-Control"] = "no-store"
    
    with get_connection() as conn:
        # Total counts
        total_messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        total_contacts = conn.execute("SELECT COUNT(*) FROM contacts WHERE is_me = 0").fetchone()[0]
        total_conversations = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        total_attachments = conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0]
        
        # Per-platform stats
        platform_rows = conn.execute("""
            SELECT platform,
                   COUNT(*) as message_count
            FROM messages
            GROUP BY platform
        """).fetchall()
        
        by_platform: Dict[str, PlatformStats] = {}
        
        for row in platform_rows:
            platform = row['platform']
            
            # Get contacts for this platform
            contacts_count = conn.execute("""
                SELECT COUNT(DISTINCT ci.contact_id)
                FROM contact_identities ci
                JOIN contacts c ON ci.contact_id = c.id
                WHERE ci.platform = ? AND c.is_me = 0
            """, (platform,)).fetchone()[0]
            
            # Get conversations for this platform
            conversations_count = conn.execute("""
                SELECT COUNT(*) FROM conversations WHERE platform = ?
            """, (platform,)).fetchone()[0]
            
            by_platform[platform] = PlatformStats(
                messages=row['message_count'],
                contacts=contacts_count,
                conversations=conversations_count,
            )
        
        media_by_platform = {
            row['platform']: row['count']
            for row in conn.execute(
                "SELECT platform, COUNT(*) as count FROM media_items GROUP BY platform"
            )
        }
        
        # Timeline stats, without the dates that stand for a missing one
        timeline_row = conn.execute("""
            SELECT MIN(timestamp) as first_message,
                   MAX(timestamp) as last_message
            FROM messages
            WHERE timestamp NOT IN ('1970-01-01T00:00:00+00:00', '2001-01-01T00:00:00+00:00')
        """).fetchone()
        
        first_message = None
        last_message = None
        
        if timeline_row['first_message']:
            first_ts = timeline_row['first_message']
            if isinstance(first_ts, str):
                first_message = datetime.fromisoformat(first_ts.replace('Z', '+00:00'))
            else:
                first_message = first_ts
        
        if timeline_row['last_message']:
            last_ts = timeline_row['last_message']
            if isinstance(last_ts, str):
                last_message = datetime.fromisoformat(last_ts.replace('Z', '+00:00'))
            else:
                last_message = last_ts
        
        # Messages by year
        year_rows = conn.execute("""
            SELECT strftime('%Y', timestamp) as year,
                   COUNT(*) as count
            FROM messages
            WHERE timestamp NOT IN ('1970-01-01T00:00:00+00:00', '2001-01-01T00:00:00+00:00')
            GROUP BY strftime('%Y', timestamp)
            ORDER BY year DESC
        """).fetchall()
        
        by_year = {row['year']: row['count'] for row in year_rows if row['year']}
        
        return StatsResponse(
            total_messages=total_messages,
            total_contacts=total_contacts,
            total_conversations=total_conversations,
            total_attachments=total_attachments,
            by_platform=by_platform,
            media_by_platform=media_by_platform,
            timeline=TimelineStats(
                first_message=first_message,
                last_message=last_message,
                by_year=by_year,
            ),
        )

