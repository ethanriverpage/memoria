"""
Date Formatting Utilities

Shared date formatting and parsing functions.
Centralizes date-related operations to follow DRY principle.
"""

from datetime import datetime, timedelta
from typing import Optional, Dict


def format_date_range(start_date: Optional[datetime], end_date: Optional[datetime]) -> str:
    """
    Format a date range for display.

    Args:
        start_date: Start datetime
        end_date: End datetime

    Returns:
        Formatted date range string
    """
    if not start_date or not end_date:
        return "Unknown date"

    # If same day, just show the date
    if start_date.date() == end_date.date():
        return start_date.strftime("%Y-%m-%d")

    # If different days, show range
    return f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"


def parse_relative_date(relative_date: str) -> Optional[Dict[str, str]]:
    """
    Parse relative date strings into ISO date strings.

    Args:
        relative_date: Relative date like "last week", "yesterday", "this month"

    Returns:
        Dictionary with 'after' and/or 'before' ISO date strings, or None if parsing fails
    """
    now = datetime.now()
    relative_date_lower = relative_date.lower().strip()

    dates = {}

    try:
        # Yesterday
        if "yesterday" in relative_date_lower:
            yesterday = now - timedelta(days=1)
            dates["after"] = yesterday.replace(hour=0, minute=0, second=0).isoformat()
            dates["before"] = yesterday.replace(hour=23, minute=59, second=59).isoformat()

        # Today
        elif "today" in relative_date_lower:
            dates["after"] = now.replace(hour=0, minute=0, second=0).isoformat()

        # Last week
        elif "last week" in relative_date_lower:
            week_ago = now - timedelta(days=7)
            dates["after"] = week_ago.isoformat()

        # Last month
        elif "last month" in relative_date_lower:
            month_ago = now - timedelta(days=30)
            dates["after"] = month_ago.isoformat()

        # This week
        elif "this week" in relative_date_lower:
            # Start of week (Monday)
            days_since_monday = now.weekday()
            week_start = now - timedelta(days=days_since_monday)
            dates["after"] = week_start.replace(hour=0, minute=0, second=0).isoformat()

        # This month
        elif "this month" in relative_date_lower:
            month_start = now.replace(day=1, hour=0, minute=0, second=0)
            dates["after"] = month_start.isoformat()

        # Last N days
        elif "last" in relative_date_lower and "day" in relative_date_lower:
            # Extract number
            import re
            match = re.search(r'(\d+)', relative_date_lower)
            if match:
                days = int(match.group(1))
                past_date = now - timedelta(days=days)
                dates["after"] = past_date.isoformat()

    except Exception as e:
        print(f"Warning: Failed to parse relative date '{relative_date}': {e}")
        return None

    return dates if dates else None

