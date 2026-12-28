"""Group the messages that share one media file.

Preprocessing gives identical files one name, but keeps an entry in every message
they were sent in. Processors use these groups to write each file once, with the
details of all its messages.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from common.text.parse import parse_timestamp_flexible


@dataclass(frozen=True)
class Occurrence:
    """One message that a media file was sent in."""

    conversation: Dict[str, Any]
    message: Dict[str, Any]
    source_path: Optional[str]

    def _sort_key(self) -> Tuple[bool, float]:
        timestamp = self.message.get("timestamp")
        parsed: Optional[datetime] = (
            parse_timestamp_flexible(timestamp) if timestamp else None
        )
        # Messages without a usable date go last
        return (parsed is None, parsed.timestamp() if parsed else 0.0)


def group_by_media(
    conversations: Iterable[Dict[str, Any]], file_hashes: Mapping[str, str]
) -> List[Tuple[str, List[Occurrence]]]:
    """Return each media file with the messages it was sent in, earliest first.

    Args:
        conversations: Conversations from metadata.json.
        file_hashes: The file_hashes of metadata.json. A name without a hash is not
            known to be one file, so its sources are kept apart.

    Returns:
        (media file name, occurrences) pairs, in the order the files first appear.
    """
    groups: Dict[Tuple[str, Optional[str]], List[Occurrence]] = {}
    for conversation in conversations:
        for message in conversation.get("messages", []):
            for media_file in message.get("media_files", []):
                source_path = message.get("source_paths", {}).get(media_file)
                key = (media_file, None if file_hashes.get(media_file) else source_path)
                groups.setdefault(key, []).append(
                    Occurrence(conversation, message, source_path)
                )
    return [
        (media_file, sorted(found, key=Occurrence._sort_key))
        for (media_file, _), found in groups.items()
    ]
