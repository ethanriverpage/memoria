"""Settings endpoints for user preferences."""

from typing import Literal, Optional
from fastapi import APIRouter
from pydantic import BaseModel

from viewer.db import get_connection, get_transaction

router = APIRouter()


# =============================================================================
# RESPONSE MODELS
# =============================================================================

class SettingsResponse(BaseModel):
    """User settings."""
    theme: str = "system"
    message_count_filter: str = "both"  # "both", "dm", "group"


class SettingsUpdateRequest(BaseModel):
    """Request to update settings."""
    theme: Optional[Literal["system", "light", "dark"]] = None
    message_count_filter: Optional[Literal["both", "dm", "group"]] = None


# =============================================================================
# ENDPOINTS
# =============================================================================

@router.get("/api/settings", response_model=SettingsResponse)
def get_settings():
    """Get user settings."""
    
    with get_connection() as conn:
        _ensure_settings_table(conn)
        
        row = conn.execute("SELECT * FROM user_settings WHERE id = 1").fetchone()
        
        if not row:
            # Nothing saved yet. Reads don't create the row: the app sends several
            # at once on first load, and they would collide.
            return SettingsResponse()
        
        return SettingsResponse(
            theme=row['theme'] or "system",
            message_count_filter=row['message_count_filter'] or "both",
        )


@router.patch("/api/settings", response_model=SettingsResponse)
def update_settings(request: SettingsUpdateRequest):
    """Update user settings."""
    
    with get_transaction() as conn:
        # Ensure table exists
        _ensure_settings_table(conn)
        
        # Ensure row exists
        conn.execute("""
            INSERT OR IGNORE INTO user_settings (id, theme, message_count_filter)
            VALUES (1, 'system', 'both')
        """)
        
        # Build update
        updates = []
        params = []
        
        if request.theme is not None:
            updates.append("theme = ?")
            params.append(request.theme)
        
        if request.message_count_filter is not None:
            updates.append("message_count_filter = ?")
            params.append(request.message_count_filter)
        
        if updates:
            conn.execute(
                f"UPDATE user_settings SET {', '.join(updates)} WHERE id = 1",
                params
            )
    
    return get_settings()


# =============================================================================
# HELPERS
# =============================================================================

def _ensure_settings_table(conn):
    """Ensure the user_settings table exists."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            id INTEGER PRIMARY KEY,
            theme TEXT DEFAULT 'system',
            message_count_filter TEXT DEFAULT 'both',
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        )
    """)
    # Databases from before message_count_filter lack its column
    columns = {row['name'] for row in conn.execute("PRAGMA table_info(user_settings)")}
    if 'message_count_filter' not in columns:
        conn.execute("ALTER TABLE user_settings ADD COLUMN message_count_filter TEXT DEFAULT 'both'")

