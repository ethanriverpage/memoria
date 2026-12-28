"""Health check endpoints."""

from datetime import datetime, timezone
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Dict

from viewer.db import get_connection

router = APIRouter()


class HealthResponse(BaseModel):
    """Health check response."""
    status: str
    timestamp: str
    components: Dict[str, str]


@router.get("/health", response_model=HealthResponse)
def health_check():
    """Health check endpoint."""
    components = {
        "api": "operational",
    }
    
    # Check database connectivity
    try:
        with get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
        components["database"] = "operational"
    except Exception as e:
        components["database"] = f"error: {str(e)}"
    
    # Determine overall status
    status = "healthy" if all(v == "operational" for v in components.values()) else "degraded"
    
    return HealthResponse(
        status=status,
        timestamp=datetime.now(timezone.utc).isoformat(),
        components=components,
    )


@router.get("/")
def root():
    """Root endpoint."""
    return {
        "name": "Messages Archive API",
        "version": "2.0.0",
        "status": "running",
    }
