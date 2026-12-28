"""Cursor-based pagination over messages ordered by time."""

import base64
import json

from viewer.api.utils.http import bad_request


def encode_cursor(timestamp: str, message_id: str) -> str:
    """Encode a position in a message list. The ID tells apart equal timestamps."""
    return base64.urlsafe_b64encode(json.dumps([timestamp, message_id]).encode()).decode()


def decode_cursor(cursor: str) -> tuple[str, str]:
    """
    Decode a cursor to its (timestamp, message ID).

    Raises:
        HTTPException: 400 if the cursor is not one of ours
    """
    try:
        timestamp, message_id = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except ValueError:
        raise bad_request("Invalid cursor") from None
    if not isinstance(timestamp, str) or not isinstance(message_id, str):
        raise bad_request("Invalid cursor")
    return timestamp, message_id
