"""Bring the details of several copies of a photo together: descriptions and dates."""

import json
import logging
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

_SOURCE = "Source: "
# Exports whose owner is "me" in messages, but used to be there with their name
_OWNED_SOURCE = re.compile(
    r"Source: (?P<platform>Instagram|Snapchat)/(?P<username>[^/]+)/messages$"
)
# Not those that were combined from another source, such as "+iMessage/mac: Ann in"
_MESSAGE = re.compile(
    r'(?P<start>- |\+(?![^"]*: ))(?P<sender>[^"]*?)(?P<rest> in ".*)$'
)
# Exports whose messages used to be there without a sender
_SENDERLESS_SOURCE = re.compile(r"Source: (?:Discord/.+|Google/.+/voice)$")
# The path is there if the message was combined from another source. "." stands for a
# part that is the same as in the source above. These often lack the conversation
_ANY_MESSAGE = re.compile(
    r'(?P<start>\s*- |\+(?:(?P<path>(?:Google|Discord|\.)/[^:"]*)(?:: |$))?)'
    r'(?P<sender>[^"(]*?)(?P<rest> ?(?:in ".*|\(\d{4}-\d\d-\d\d\))?)$'
)
# A message that was combined from another source, such as "+iMessage/mac: Ann in ...".
# Older descriptions lacked everything after the sender, and sometimes the sender too
_COMBINED = re.compile(r'\+(?P<path>[^:"]+): (?P<sender>[^"]*?) ?\bin "')
_WITHOUT_CHAT = re.compile(
    r'\+(?P<path>[^:"]+?)(?:: (?P<sender>[^"]*?))??(?::? \(\d{4}-\d\d-\d\d\))?$'
)
_Block = Tuple[str, List[str]]  # A source, and what is known from it


class Details(NamedTuple):
    """What a file says about its photo or video.

    Attributes:
        description: The description, or "".
        taken: When it was taken, without a time zone.
    """

    description: str = ""
    taken: Optional[datetime] = None


def read_details(files: Sequence[Path]) -> Dict[Path, Details]:
    """Read the details of files. Those that can't be read are missing."""
    found: Dict[Path, Details] = {}
    for start in range(0, len(files), 200):
        try:
            found.update(_read_batch(files[start : start + 200]))
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            logger.warning(
                "Could not read the details of some files: %s", type(e).__name__
            )
    return found


def _read_batch(files: Sequence[Path]) -> Dict[Path, Details]:
    # A line break would end the name early, and could add an option
    names = {str(p.absolute()): p for p in files if not re.search(r"[\r\n]", str(p))}
    if not names:
        return {}
    options = ["-j", "-q", "-q", "-charset", "filename=utf8"]
    options += ["-api", "largefilesupport=1"]
    # The same tags in the same order as Immich
    options += ["-ImageDescription", "-Description", "-DateTimeOriginal", "-CreateDate"]
    with tempfile.NamedTemporaryFile("wb", suffix=".args") as arguments:
        arguments.write(b"\n".join(os.fsencode(line) for line in [*options, *names]))
        arguments.flush()
        done = subprocess.run(
            ["exiftool", "-@", arguments.name],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=600,
            check=False,  # 1 if any of the files has a problem
        )
    text = done.stdout.decode("utf-8", errors="surrogateescape")
    result = {}
    for entry in json.loads(text) if text.strip() else []:
        path = names.get(entry["SourceFile"])
        if path:
            description = (
                entry.get("ImageDescription") or entry.get("Description") or ""
            )
            taken = entry.get("DateTimeOriginal") or entry.get("CreateDate")
            result[path] = Details(str(description), _parse_taken(taken))
    return result


def _parse_taken(value: Any) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value)[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def is_ready(asset: Dict[str, Any]) -> bool:
    """Whether Immich has read the details of a file yet."""
    return bool((asset.get("exifInfo") or {}).get("exifImageWidth"))


def get_description(asset: Dict[str, Any]) -> str:
    """Return the description of an asset."""
    return (asset.get("exifInfo") or {}).get("description") or ""


def can_merge(description: str) -> bool:
    """Whether memoria wrote a description, or there is none."""
    return not description.strip() or description.lstrip().startswith(_SOURCE)


def merge_descriptions(current: str, others: Iterable[str]) -> str:
    """Add what other copies say to a description.

    Args:
        current: The description to keep.
        others: Descriptions of the other copies.

    Returns:
        The current text, followed by the messages and sources that it lacks. Senders
        and conversations that it lacks are filled in. It stays as it is if memoria
        didn't write it.
    """
    if not can_merge(current):
        return current
    blocks = _split(current)
    for other in others:
        _fill_senders(blocks, other)
        _fill_chats(blocks, other)
        _add(blocks, other)
    return _join(blocks) if blocks != _split(current) else correct_senders(current)


def correct_senders(description: str) -> str:
    """Name the owner of an export as "me" where older descriptions didn't.

    Only where the description alone shows that they sent the message: on Discord, only
    messages of the owner used to have no sender, and combined messages from Google Voice had the
    username of the export.
    """
    source: List[str] = []
    lines = description.split("\n")
    for i, line in enumerate(lines):
        if line.startswith(_SOURCE):
            source = line[len(_SOURCE) :].strip().split("/")
            continue
        message = _ANY_MESSAGE.match(line) if source else None
        if not message:
            continue
        origin = _origin(message["path"], source)
        if origin[0] == "Discord":
            is_owner = not message["sender"]
        else:
            is_owner = origin[::2] == ["Google", "voice"] and (
                message["sender"] == origin[1]
            )
        if is_owner:
            start = message["start"] + (": " if line == message["start"] else "")
            lines[i] = f"{start}me {message['rest'].lstrip()}".rstrip()
    return "\n".join(lines)


def _origin(path: Optional[str], source: List[str]) -> List[str]:
    """Return the parts of a path, with those that are the same as in the source."""
    parts = path.split("/") if path else source
    same = zip_longest(parts, source[: len(parts)])
    return [ours or "" if part == "." else part for part, ours in same]


def missing_lines(current: str, other: str) -> str:
    """Return the messages and sources that merge_descriptions() would add."""
    return _join(_add(_split(current), other))


def pair_lines(original: str, shown: str) -> Dict[Tuple[str, str], str]:
    """Find out how the lines of a description look after people were renamed in it.

    Returns:
        New lines by source and original line. Those of a source are missing if it has
        another number of lines now, so that there is no telling which is which.
    """
    pairs: Dict[Tuple[str, str], str] = {}
    for (source, before), (same, after) in zip(_split(original), _split(shown)):
        if _squeeze(source) == _squeeze(same) and len(before) == len(after):
            for old, new in zip(before, after):
                pairs[_squeeze(source), _squeeze(old)] = new
    return pairs


def replace_lines(description: str, pairs: Dict[Tuple[str, str], str]) -> str:
    """Replace the lines of a description that pair_lines() found."""
    return _join(
        (
            source,
            [pairs.get((_squeeze(source), _squeeze(line)), line) for line in lines],
        )
        for source, lines in _split(description)
    )


def _add(blocks: List[_Block], other: str) -> List[_Block]:
    """Add what a description says to blocks, and return what was new."""
    if not other.strip() or not can_merge(other):
        return []
    added: List[_Block] = []
    for source, lines in _split(other):
        same = [b for b in blocks if _squeeze(b[0]) == _squeeze(source)]
        if not same:
            blocks.append((source, lines))
            added.append((source, list(lines)))
            continue
        before = [line for _, some in same for line in some]
        known = {_message_key(line, source) for line in before}
        known |= _find_renamed_owner(source, before, lines)
        senderless = {_without_sender(line, source) for line in before}
        with_chat = _chat_keys(before, source)
        without_chat = {_key_without_chat(line, source) for line in before} - {None}
        missing = [
            line
            for line in lines
            if _message_key(line, source) not in known | senderless
            # It is there without a sender, such as in a caption with contact names
            and _without_sender(line, source) not in known
            # The same goes for the conversation, on either side
            and _key_without_chat(line, source) not in with_chat
            and not without_chat & _chat_keys([line], source)
        ]
        if missing:
            same[0][1].extend(missing)
            added.append((source, missing))
    return added


def _join(blocks: Iterable[_Block]) -> str:
    return "\n".join(line for source, lines in blocks for line in (source, *lines))


def _split(description: str) -> List[_Block]:
    """Split a description into its sources and what is known from each."""
    blocks: List[_Block] = []
    for line in correct_senders(description.strip()).splitlines():
        if line.startswith(_SOURCE) or not blocks:
            blocks.append((line, []))
        elif line.strip():
            blocks[-1][1].append(line)
    return blocks


def _message_key(line: str, source: str) -> str:
    """Return what to compare.

    Some groups used to be written as "DM with" too, and the owner of an Instagram or
    Snapchat export with their name instead of "me".
    """
    key = _squeeze(line).replace('in "DM with ', 'in "', 1)
    owner = _OWNED_SOURCE.match(_squeeze(source))
    message = _MESSAGE.match(key)
    if owner and message and message["sender"].lower() == owner["username"].lower():
        return f'{message["start"]}me{message["rest"]}'
    return key


def _without_sender(line: str, source: str) -> str:
    """Return the key that a message had before its sender was added."""
    key = _message_key(line, source)
    message = _MESSAGE.match(key)
    if message and _SENDERLESS_SOURCE.match(_squeeze(source)):
        return message["start"] + message["rest"].lstrip()
    return key


def _fill_senders(blocks: List[_Block], other: str) -> None:
    """Replace messages without a sender with the same ones that have it."""
    if not can_merge(other):
        return
    named: Dict[Tuple[str, str], List[str]] = {}
    for source, lines in _split(other):
        for line in lines:
            key = _without_sender(line, source)
            if key != _message_key(line, source):
                named.setdefault((_squeeze(source), key), []).append(line)
    for source, lines in blocks:
        filled: List[str] = []
        for line in lines:
            key = _squeeze(source), _message_key(line, source)
            if key in named:
                filled += [n for n in named[key] if n not in lines and n not in filled]
            else:
                filled.append(line)
        lines[:] = filled


def _key_without_chat(line: str, source: str) -> Optional[Tuple[str, str]]:
    """Return the path and sender of a combined message that lacks its conversation."""
    message = _WITHOUT_CHAT.match(_squeeze(line))
    return _combined_key(message, source) if message else None


def _chat_keys(lines: Iterable[str], source: str) -> Set[Tuple[str, str]]:
    """Return what _key_without_chat() gives for older versions of combined messages."""
    found = set()
    for line in lines:
        message = _COMBINED.match(_squeeze(line))
        if message:
            path, sender = _combined_key(message, source)
            found |= {(path, sender), (path, "")}
    return found


def _combined_key(message: "re.Match[str]", source: str) -> Tuple[str, str]:
    parts = _squeeze(source)[len(_SOURCE) :].split("/")
    path = "/".join(_origin(message["path"], parts))
    sender = message["sender"] or ""
    owner = _OWNED_SOURCE.match(_SOURCE + path)
    if owner and sender.lower() == owner["username"].lower():
        sender = "me"
    return path, sender


def _fill_chats(blocks: List[_Block], other: str) -> None:
    """Replace combined messages without a conversation with those that have it."""
    if not can_merge(other):
        return
    complete = _split(other)
    for source, lines in blocks:
        same = [
            line
            for theirs, some in complete
            if _squeeze(theirs) == _squeeze(source)
            for line in some
        ]
        known = {_message_key(line, source) for line in lines}
        filled: List[str] = []
        for line in lines:
            key = _key_without_chat(line, source)
            found = [n for n in same if key and key in _chat_keys([n], source)]
            if not found:
                filled.append(line)
            for new in found:
                if _message_key(new, source) not in known:
                    known.add(_message_key(new, source))
                    filled.append(new)
        lines[:] = filled


def _find_renamed_owner(
    source: str, before: Iterable[str], lines: Iterable[str]
) -> Set[str]:
    """Find messages that have "me" on one side, and the owner's name on the other.

    Instagram captions used to have the display name of the owner, which isn't in the
    source. It must be the only sender that the side with "me" doesn't know. The other
    person of a chat can't be the owner, and the chat is named after them.

    Returns:
        Keys of those from lines, which are not new
    """
    owner = _OWNED_SOURCE.match(_squeeze(source))
    if not owner or owner["platform"] != "Instagram":
        return set()

    def senders(side: Iterable[str]) -> Dict[Tuple[str, str], Set[str]]:
        found: Dict[Tuple[str, str], Set[str]] = {}
        for line in side:
            message = _MESSAGE.match(_message_key(line, source))
            if message:
                key = message["start"], message["rest"]
                found.setdefault(key, set()).add(message["sender"])
        return found

    old, new = senders(before), senders(lines)
    same = set()
    for start, rest in old.keys() & new.keys():
        ours, theirs = old[start, rest], new[start, rest]
        if ("me" in ours) == ("me" in theirs):
            continue
        with_me, without = (ours, theirs) if "me" in ours else (theirs, ours)
        names = {n for n in without - with_me if not rest.startswith(f' in "{n}"')}
        if len(names) == 1:
            sender = "me" if with_me is theirs else names.pop()
            same.add(f"{start}{sender}{rest}")
    return same


def _squeeze(text: str) -> str:
    return " ".join(text.split())


def find_improvements(
    asset: Dict[str, Any], copies: Iterable[Details]
) -> Dict[str, Any]:
    """Find out what other copies know about an asset that Immich doesn't.

    Args:
        asset: The asset, with its exifInfo. Immich must have read its details already.
        copies: Details of files with the same photo or video.

    Returns:
        What to change, in the form that Immich takes. Empty if there is nothing.
    """
    copies = list(copies)
    changes: Dict[str, Any] = {}
    current = get_description(asset)
    merged = merge_descriptions(current, [c.description for c in copies])
    if merged != current:
        changes["description"] = merged
    taken = _more_exact_time(asset, [c.taken for c in copies if c.taken])
    if taken:
        changes["dateTimeOriginal"] = taken
    return changes


def asset_times(asset: Dict[str, Any]) -> Optional[Tuple[datetime, datetime]]:
    """Return when an asset was taken: in UTC, and on the clock where it was taken."""
    try:
        utc = _parse_time((asset.get("exifInfo") or {})["dateTimeOriginal"])
        return utc, _parse_time(asset["localDateTime"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _parse_time(text: str) -> datetime:
    time = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return time.astimezone(timezone.utc).replace(tzinfo=None)


def _more_exact_time(asset: Dict[str, Any], taken: List[datetime]) -> Optional[str]:
    """Find the seconds, if Immich only knows the minute. Some exports leave them out."""
    times = asset_times(asset)
    if not times or times[0].second or times[0].microsecond:
        return None
    utc, local = times
    for time in taken:
        # Videos hold the time in UTC
        if time.second and time.replace(second=0) in (utc, local):
            offset = timezone(
                timedelta(minutes=round((local - utc).total_seconds() / 60))
            )
            exact = (local + timedelta(seconds=time.second)).replace(tzinfo=offset)
            return exact.isoformat()
    return None
