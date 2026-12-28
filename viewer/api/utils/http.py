"""Helpers shared by the API routes."""

from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException


def content_disposition(filename: str, disposition: str = "attachment") -> str:
    """Build a Content-Disposition header that is valid for any filename."""
    fallback = "".join(
        c if c.isascii() and c.isprintable() and c not in '"\\' else "_"
        for c in filename
    )
    return f"{disposition}; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def like_contains(term: str) -> str:
    """Build a LIKE pattern for text containing term. Use with ESCAPE '\\'."""
    for char in ("\\", "%", "_"):
        term = term.replace(char, f"\\{char}")
    return f"%{term}%"


def split_list(value: Optional[str]) -> list[str]:
    """Split a comma-separated query parameter."""
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def bad_request(message: str) -> HTTPException:
    """Build the error for a parameter that cannot be used."""
    return HTTPException(
        status_code=400,
        detail={"error": {"code": "INVALID_REQUEST", "message": message, "details": {}}},
    )


def in_clause(column: str, values: list[str]) -> str:
    """Build "column IN (?, ?)" for a list of values."""
    return f"{column} IN ({','.join('?' * len(values))})"


def date_bounds(start: Optional[str], end: Optional[str]) -> list[tuple[str, str]]:
    """
    Turn an inclusive date range into conditions on message timestamps.

    Dates may be days (YYYY-MM-DD, in UTC) or ISO 8601 times.

    Returns:
        (operator, timestamp) pairs
    """
    bounds = []
    if start:
        bounds.append((">=", _parse_date(start).isoformat()))
    if end:
        moment = _parse_date(end)
        if len(end) == 10:
            bounds.append(("<", (moment + timedelta(days=1)).isoformat()))
        else:
            bounds.append(("<=", moment.isoformat()))
    return bounds


def _parse_date(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise bad_request(f"Invalid date: {value}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)
