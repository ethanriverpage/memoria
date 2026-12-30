"""Read Snapchat's "My Data" zips the way they are downloaded.

An export is a folder with all of its zips, such as mydata~123.zip and
mydata~123-2.zip. They are unpacked into the structure that the Snapchat processors
read:

    messages/json/, messages/chat_media/
    memories/media/, memories/overlays/, memories/metadata.json

The zips themselves are never changed.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import struct
import zipfile
import zlib
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, NamedTuple, Optional, Tuple

from common.files.types import ALL_EXTENSIONS, UNSUPPORTED_EXTENSIONS

logger = logging.getLogger(__name__)

HISTORIES = ("chat_history.json", "snap_history.json")

_MEMORY = re.compile(r"memories/(?P<key>\d{4}-\d\d-\d\d_[^/]+)-(?P<kind>main|overlay)\.\w+")
_CHAT_MEDIA = re.compile(r"chat_media/[^/.][^/]*")
_MEMORIES_LIST = "json/memories_history.json"
_LOCATION = re.compile(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_DATE = "%Y-%m-%d %H:%M:%S UTC"

# Extra field with the exact time in UTC. The normal time of a zip entry has no time
# zone and only even seconds
_EXACT_TIME = 0x5455

_SPARE_BYTES = 500 * 1024 * 1024


class SnapchatZipError(Exception):
    """The zips can't be used. The message is meant for the user."""


class _Entry(NamedTuple):
    archive: zipfile.ZipFile
    info: zipfile.ZipInfo

    @property
    def content(self) -> Tuple[int, int]:
        return self.info.CRC, self.info.file_size

    @property
    def time(self) -> int:
        extra = self.info.extra
        while len(extra) >= 4:
            tag, size = struct.unpack("<HH", extra[:4])
            if tag == _EXACT_TIME and size >= 5 and extra[4] & 1:
                return struct.unpack("<i", extra[5:9])[0]
            extra = extra[4 + size :]
        year, month, day, *clock = self.info.date_time
        try:
            date = datetime(year, month, day, *clock, tzinfo=timezone.utc)
        except ValueError:  # Such as a month of 0
            return 0
        return int(date.timestamp())


def has_messages(export: Path) -> bool:
    """Whether the zips in a folder have the chat history."""
    names = _names(export)
    return all(f"json/{name}" in names for name in HISTORIES)


def has_memories(export: Path) -> bool:
    """Whether the zips in a folder have Memories."""
    return count_memories(export) > 0


def count_memories(export: Path) -> int:
    """Return how many Memories the zips in a folder have, or 0 without their list."""
    names = _names(export)
    if _MEMORIES_LIST not in names:
        return 0
    matches = map(_MEMORY.fullmatch, names)
    return sum(match is not None and match["kind"] == "main" for match in matches)


def unpacked_size(export: Path) -> int:
    """Return how many bytes the zips of a Snapchat export need when unpacked."""
    if not (has_messages(export) or has_memories(export)):
        return 0
    with _open(export, strict=False) as entries:
        return sum(entry.info.file_size for entry in entries)


def signature(export: Path) -> str:
    """Return a short text that changes if the zips do."""
    found = [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in _zips(export)]
    return hashlib.sha256(repr(found).encode()).hexdigest()[:12]


def read_history(export: Path, name: str) -> Optional[bytes]:
    """Return one of the HISTORIES, or None if the zips don't have it."""
    with _open(export, strict=False) as entries:
        entry = _find(entries, f"json/{name}")
        return entry.archive.read(entry.info) if entry else None


def unpack_messages(export: Path, target: Path) -> None:
    """Unpack the chat history and its media into target/messages.

    Raises:
        SnapchatZipError: If the zips can't be used
    """
    with _open(export) as entries:
        histories = {name: _find(entries, f"json/{name}") for name in HISTORIES}
        media = _select(e for e in entries if _CHAT_MEDIA.fullmatch(e.info.filename))
        _check_space(target, [*media.values(), *filter(None, histories.values())])
        for name, entry in histories.items():
            if entry is None:
                raise SnapchatZipError(f"The Snapchat zips have no {name}.")
            _extract(entry, target / "messages/json" / name)
        (target / "messages/chat_media").mkdir(parents=True, exist_ok=True)
        for name, entry in media.items():
            _extract(entry, target / "messages/chat_media" / name)
    logger.info("Unpacked %d chat media files from the Snapchat zips", len(media))


def unpack_memories(export: Path, target: Path) -> None:
    """Unpack the Memories into target/memories, and write their metadata.json.

    Raises:
        SnapchatZipError: If the zips can't be used
    """
    with _open(export) as entries:
        files = _select(e for e in entries if _MEMORY.fullmatch(e.info.filename))
        listed = _find(entries, _MEMORIES_LIST)
        if listed is None:
            raise SnapchatZipError("The Snapchat zips have no memories_history.json.")
        metadata = _describe_memories(files, _read_memories_list(listed))
        _check_space(target, list(files.values()))
        folders = {"main": target / "memories/media", "overlay": target / "memories/overlays"}
        for folder in folders.values():
            folder.mkdir(parents=True, exist_ok=True)
        for name, entry in files.items():
            _extract(entry, folders[_kind(name)] / name)
    (target / "memories/metadata.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )
    logger.info("Unpacked %d Memories from the Snapchat zips", len(metadata))


def unpack_unread_media(export: Path, target: Path) -> int:
    """Unpack the photos and videos that the other functions leave out.

    Those are in other folders of the zips, or have names that Snapchat didn't use so
    far. Nothing is done if there are no zips with messages or Memories.

    Returns:
        Number of files
    """
    messages, memories = has_messages(export), has_memories(export)
    if not (messages or memories):
        return 0

    def is_unread(entry: _Entry) -> bool:
        name = entry.info.filename
        if messages and _CHAT_MEDIA.fullmatch(name):
            return False
        if memories and _MEMORY.fullmatch(name):
            return False
        suffix = os.path.splitext(name)[1].lower()
        return suffix in ALL_EXTENSIONS | UNSUPPORTED_EXTENSIONS

    with _open(export, strict=False) as entries:
        files = _select(filter(is_unread, entries))
        if files:
            _check_space(target, list(files.values()))
        for name, entry in files.items():
            _extract(entry, target / name)
    return len(files)


def _zips(export: Path) -> List[Path]:
    try:
        return sorted(
            path
            for path in export.iterdir()
            if path.suffix.lower() == ".zip"
            and not path.name.startswith(".")
            and path.is_file()
        )
    except OSError:
        return []


@contextmanager
def _open(export: Path, strict: bool = True) -> Iterator[List[_Entry]]:
    """List the files in all zips of an export, which stay open meanwhile."""
    archives: List[zipfile.ZipFile] = []
    try:
        for path in _zips(export):
            try:
                archives.append(zipfile.ZipFile(path))
            except (OSError, zipfile.BadZipFile) as e:
                # Going on would quietly leave out everything in it
                if strict:
                    raise SnapchatZipError(
                        f"{path.name} is damaged or incomplete. Download it again."
                    ) from e
        yield [_Entry(a, i) for a in archives for i in a.infolist() if not i.is_dir()]
    finally:
        for archive in archives:
            archive.close()


def _names(export: Path) -> set:
    with _open(export, strict=False) as entries:
        return {entry.info.filename for entry in entries}


def _find(entries: List[_Entry], name: str) -> Optional[_Entry]:
    found = [entry for entry in entries if entry.info.filename == name]
    if len({entry.content for entry in found}) > 1:
        raise SnapchatZipError(
            "The Snapchat zips are from different exports. Use a folder for each export."
        )
    return found[0] if found else None


def _select(entries: Iterable[_Entry]) -> Dict[str, _Entry]:
    """Choose a file name for every file.

    Snapchat repeats names, even within a zip. Mostly these are copies, of which one is
    enough, but the content can also differ. Then all versions are kept.
    """
    versions: Dict[str, Dict[Tuple[int, int], _Entry]] = defaultdict(dict)
    for entry in entries:
        same = versions[entry.info.filename.rsplit("/", 1)[-1]]
        known = same.get(entry.content)
        # Always the earliest, so that a video and its overlay keep the same time
        if known is None or entry.time < known.time:
            same[entry.content] = entry

    chosen: Dict[str, _Entry] = {}
    for name, same in versions.items():
        stem, suffix = os.path.splitext(name)
        for entry in sorted(same.values(), key=lambda e: (e.time, e.content)):
            unique, number = name, 1
            while unique in chosen or (number > 1 and unique in versions):
                number += 1
                unique = f"{stem}-{number}{suffix}"
            chosen[unique] = entry
    return chosen


def _extract(entry: _Entry, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # Reading to the end also checks the content
        with entry.archive.open(entry.info) as source, open(path, "xb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
    except (zipfile.BadZipFile, zlib.error, EOFError) as e:
        name = Path(entry.archive.filename or "").name
        raise SnapchatZipError(f"{name} is damaged. Download it again.") from e
    # Messages and overlays are matched by this time
    os.utime(path, (entry.time, entry.time))


def _check_space(target: Path, entries: List[_Entry]) -> None:
    existing = next(p for p in (target, *target.absolute().parents) if p.exists())
    needed = sum(entry.info.file_size for entry in entries) + _SPARE_BYTES
    if shutil.disk_usage(existing).free < needed:
        raise SnapchatZipError(
            "There isn't enough free space to unpack the Snapchat zips. "
            f"{needed / 10**9:.1f} GB are needed."
        )


def _kind(name: str) -> str:
    match = _MEMORY.fullmatch(f"memories/{name}")
    assert match
    return match["kind"]


def _read_memories_list(entry: _Entry) -> List[Dict[str, Any]]:
    try:
        listed = json.loads(entry.archive.read(entry.info))["Saved Media"]
        return [item for item in listed if isinstance(item, dict)]
    except (ValueError, KeyError, TypeError):
        # It only adds the locations
        logger.warning("memories_history.json can't be read, so locations are left out")
        return []


def _describe_memories(
    files: Dict[str, _Entry], listed: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Describe Memories like SnapchatMemoriesPreprocessor expects them.

    Snapchat's list has no file names. But the files have the exact time of their entry.
    """
    by_time: Dict[Tuple[int, bool], List[Dict[str, Any]]] = defaultdict(list)
    for item in listed:
        try:
            date = datetime.strptime(str(item.get("Date")), _DATE)
        except ValueError:
            continue
        time = int(date.replace(tzinfo=timezone.utc).timestamp())
        by_time[time, item.get("Media Type") == "Video"].append(item)

    overlays = {}
    for name in files:
        match = _MEMORY.fullmatch(f"memories/{name}")
        if match and match["kind"] == "overlay":
            overlays[match["key"]] = name

    memories, found, ambiguous = [], Counter(), 0
    for name, entry in sorted(files.items()):
        match = _MEMORY.fullmatch(f"memories/{name}")
        if not match or match["kind"] != "main":
            continue
        is_video = name.lower().endswith((".mp4", ".mov"))
        memory: Dict[str, Any] = {
            "date": datetime.fromtimestamp(entry.time, timezone.utc).strftime(_DATE),
            "media_type": "Video" if is_video else "Image",
            "media_filename": name,
        }
        if match["key"] in overlays:
            memory["overlay_filename"] = overlays[match["key"]]
        found[entry.time, is_video] += 1
        # Several can be from the same second. Then only a shared location is certain
        locations = {_location(i) for i in by_time.get((entry.time, is_video), [])}
        if len(locations) > 1:
            ambiguous += 1
        elif locations and (location := locations.pop()):
            memory["latitude"], memory["longitude"] = location
        memories.append(memory)

    if ambiguous:
        logger.info(
            "%d Memories have no location, as others from the same second differ", ambiguous
        )
    missing = sum(max(0, len(items) - found[key]) for key, items in by_time.items())
    if missing:
        logger.warning(
            "Snapchat lists %d Memories that are not in the zips. "
            "Check that all zips of the export are in the folder",
            missing,
        )
    return memories


def _location(item: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    match = _LOCATION.search(str(item.get("Location") or ""))
    if not match:
        return None
    latitude, longitude = float(match[1]), float(match[2])
    # Snapchat writes 0, 0 if it has no location
    if not (latitude or longitude) or abs(latitude) > 90 or abs(longitude) > 180:
        return None
    return latitude, longitude
