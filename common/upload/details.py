"""Bring the details of several copies of a photo together: descriptions and dates."""

import json
import logging
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

_SOURCE = "Source: "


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
        The current text, followed by the messages and sources that it lacks. It stays
        as it is if memoria didn't write it.
    """
    if not can_merge(current):
        return current
    blocks = _split(current)
    changed = False
    for other in others:
        if not other.strip() or not can_merge(other):
            continue
        for source, lines in _split(other):
            same = [b for b in blocks if _squeeze(b[0]) == _squeeze(source)]
            if not same:
                blocks.append((source, lines))
                changed = True
                continue
            known = {_squeeze(line) for _, some in same for line in some}
            missing = [line for line in lines if _squeeze(line) not in known]
            same[0][1].extend(missing)
            changed = changed or bool(missing)
    if not changed:
        return current
    return "\n".join(line for source, lines in blocks for line in (source, *lines))


def _split(description: str) -> List[Tuple[str, List[str]]]:
    """Split a description into its sources and what is known from each."""
    blocks: List[Tuple[str, List[str]]] = []
    for line in description.strip().splitlines():
        if line.startswith(_SOURCE) or not blocks:
            blocks.append((line, []))
        elif line.strip():
            blocks[-1][1].append(line)
    return blocks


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
