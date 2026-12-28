"""Find and replace the people in a caption that memoria wrote.

common/dedup/description.py describes the format. Only the sender and the name of the
conversation are ever replaced. The message and everything else stay as they are.
"""

import re
from typing import Callable, NamedTuple, Optional

PLATFORMS = ("Google", "Instagram", "Snapchat", "Discord", "iMessage")

_SOURCE = re.compile(rf"Source: (?P<path>(?:{'|'.join(PLATFORMS)})(?:/.*)?)$")
# "  - " starts a message of the first source, "+" one that was combined into it. The
# path is there if that one is from another source. "." stands for an equal part
_PREFIX = re.compile(
    rf"(?:\s*- |\+(?:(?P<path>(?:{'|'.join(PLATFORMS)}|\.)(?:/[^:\"]*)?): )?)"
)
_IN_CONVERSATION = re.compile(r'(?P<sender>[^"]*?)(?P<in>(?:^| )in ")(?P<name>[^"]*)"')
_SENDER_ONLY = re.compile(r'(?P<sender>[^"]+?)(?=: "|$)')
_DM = "DM with "


class Person(NamedTuple):
    """Someone as a caption names them."""

    platform: str
    service: str
    text: str
    is_title: bool = False  # The name of a conversation, which could be a group


Resolve = Callable[[Person], Optional[str]]


def normalize(caption: Optional[str]) -> str:
    """Return a caption without the differences that Immich makes when it saves one."""
    return (caption or "").replace("\r\n", "\n").strip()


def is_from_memoria(caption: str) -> bool:
    return bool(_SOURCE.match(caption.split("\n", 1)[0]))


def rename_people(caption: str, resolve: Resolve) -> str:
    """Replace the people in a caption.

    Args:
        caption: Text of the caption.
        resolve: Returns the name for a person, or None to leave them as they are.

    Returns:
        The new caption. Messages of a source that are the same after this are only
        there once.
    """
    if not is_from_memoria(caption):
        return caption
    source: list = []
    result: list = []
    start = 0
    for line in caption.split("\n"):
        # Uploads add the sources of other copies below the first one
        header = _SOURCE.match(line)
        if header:
            source = header["path"].split("/")
            start = len(result)
            result.append(line)
            continue
        new = _rename_line(line, source, resolve)
        if new != line and new in result[start:]:
            continue
        result.append(new)
    return "\n".join(result)


def _rename_line(line: str, source: list, resolve: Resolve) -> str:
    prefix = _PREFIX.match(line)
    if not prefix:
        return line
    platform, service = _origin(prefix["path"], source)
    start, rest = line[: prefix.end()], line[prefix.end() :]

    def name(text: str, is_title: bool = False) -> str:
        if not text:
            return text
        return _clean(resolve(Person(platform, service, text, is_title))) or text

    match = _IN_CONVERSATION.match(rest)
    if match:
        title = match["name"]
        if title.startswith(_DM):
            title = _DM + name(title[len(_DM) :])
        else:
            title = name(title, is_title=True)
        sender = name(match["sender"])
        return f'{start}{sender}{match["in"]}{title}"{rest[match.end():]}'
    match = _SENDER_ONLY.match(rest)
    if match:
        return start + name(match["sender"]) + rest[match.end() :]
    return line


def _origin(path: Optional[str], source: list) -> tuple:
    """Return the platform and the service that a line is from."""
    parts = path.split("/") if path else source
    platform = source[0] if parts[0] == "." else parts[0]
    return platform, parts[2] if len(parts) > 2 else ""


def _clean(name: Optional[str]) -> str:
    """Keep a name from breaking the format, so that it can be read again."""
    return " ".join((name or "").replace('"', "'").split())
