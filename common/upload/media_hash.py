"""Recognize files with the same media data, whatever details were written into them.

memoria writes dates, places and descriptions into its output, so two copies of a
photo from overlapping backups differ as files. Their media data is the same.

ExifTool's ImageDataHash covers that data and ignores metadata. By itself it would
match too much: it leaves out what a decoder needs to read the data, such as the size,
the palette or the quantization tables, and videos that are attached to a photo. Two
plain pictures of different shapes can have the same ImageDataHash. So the media hash
here combines it with those parts. It has to be exact: a wrong match loses a photo.

A video with an overlay is encoded again in every run, and is never the same file twice.
It is recognized by the video and the overlay that it was made from.
"""

import hashlib
import json
import logging
import mmap
import os
import re
import struct
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, NamedTuple, Optional, Sequence

from common.files.written import read_record
from common.output.progress import futures_progress

logger = logging.getLogger(__name__)

PHASE_UPLOAD = "Upload"

# Files for one ExifTool process. Small enough that a crash or timeout costs little
_BATCH_SIZE = 200
_TIMEOUT = 1800
# More processes than this mostly wait for the disk
_MAX_PROCESSES = 8

# The start of a JPEG segment. FF 00 and FF D0 to D7 are part of the picture
_JPEG_MARKER = re.compile(rb"\xff+[^\x00\xd0-\xd7\xff]", re.S)

_NO_DATA = hashlib.sha256().hexdigest()

# Types for which ExifTool has an ImageDataHash since version 12.60 or earlier
_HASHED_BY_EXIFTOOL = {
    *(".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".avif"),
    *(".tif", ".tiff", ".dng", ".mp4", ".mov", ".m4v", ".m4a", ".avi", ".wav"),
}

# What decides how the media data is read, apart from what the functions below find
_FORMAT_TAGS = (
    "ImageWidth",
    "ImageHeight",
    "BitsPerSample",
    "SamplesPerPixel",
    "PhotometricInterpretation",
    "Compression",
    "CompressorID",
    "MediaDuration",
    "SampleRate",
    "NumChannels",
    "AudioSampleRate",
    "AudioChannels",
)
# Groups that hold these tags only as metadata, which can differ between copies
_METADATA_GROUPS = ("XMP", "ExifIFD", "Composite", "ICC", "IPTC", "Photoshop", "MPF")


class Media(NamedTuple):
    """What is known about the media data of a file.

    Attributes:
        hash: The same for files with the same media data. None if it isn't known.
        content_id: Shared by the photo and the video of a Live Photo.
    """

    hash: Optional[str]
    content_id: Optional[str] = None


class HashingError(Exception):
    """The media data of a file could not be read."""


def read_media(
    files: Sequence[Path], threads: int = 4, show_progress: bool = True
) -> Dict[Path, Media]:
    """Hash the media data of files.

    Args:
        files: Files to read.
        threads: Number of ExifTool processes at once.
        show_progress: Whether to report progress.

    Returns:
        What is known about each file. Problems are logged, not raised.
    """
    batches = [files[i : i + _BATCH_SIZE] for i in range(0, len(files), _BATCH_SIZE)]
    result: Dict[Path, Media] = {}
    if not batches:
        return result
    with ThreadPoolExecutor(max(1, min(threads, _MAX_PROCESSES))) as executor:
        futures = {executor.submit(_read_batch, batch): batch for batch in batches}
        done = as_completed(futures)
        if show_progress:
            done = futures_progress(
                futures, PHASE_UPLOAD, "Comparing media", batched=True
            )
        try:
            for future in done:
                result.update(future.result())
        except BaseException:  # Ctrl+C: don't work through the rest first
            for future in futures:
                future.cancel()
            raise
    failed = sum(media.hash is None for media in result.values())
    if failed:
        logger.warning(
            "Could not read the media data of %d file(s). They can't be recognized in "
            "other backups. This needs ExifTool 12.60 or newer.",
            failed,
        )
    return result


def _read_batch(files: Sequence[Path]) -> Dict[Path, Media]:
    try:
        tags = _run_exiftool(files)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        logger.warning("ExifTool could not read %d file(s): %s", len(files), e)
        tags = {}
    result = {}
    records: Dict[Path, Dict[str, str]] = {}
    for path in files:
        found = tags.get(str(path), {})
        try:
            media_hash = _hash_overlay_video(path, records) or _hash_media(path, found)
        except Exception as e:  # Decoders fail in many ways on damaged files
            logger.debug("Could not hash %s: %s", path, e)
            media_hash = None
        result[path] = Media(media_hash, _content_id(found))
    return result


def _run_exiftool(files: Sequence[Path]) -> Dict[str, Dict[str, Any]]:
    """Return the tags of each file, by path. Files that can't be read are missing."""
    # A line break would end the name early, and could add an option
    names = [str(p.absolute()) for p in files if not re.search(r"[\r\n]", str(p))]
    if not names:
        return {}
    options = ["-j", "-n", "-a", "-G1", "-q", "-q", "-charset", "filename=utf8"]
    options += ["-api", "largefilesupport=1", "-api", "ImageHashType=SHA256"]
    tags = ("ImageDataHash", "ContentIdentifier", "MediaGroupUUID", *_FORMAT_TAGS)
    options += [f"-{tag}" for tag in tags]
    with tempfile.NamedTemporaryFile("wb", suffix=".args") as arguments:
        arguments.write(b"\n".join(os.fsencode(line) for line in options + names))
        arguments.flush()
        done = subprocess.run(
            ["exiftool", "-@", arguments.name],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=_TIMEOUT,
            check=False,  # 1 if any of the files has a problem
        )
    if not done.stdout.strip():
        return {}
    entries = json.loads(done.stdout.decode("utf-8", errors="surrogateescape"))
    by_name = {entry["SourceFile"]: entry for entry in entries}
    return {
        str(p): by_name[str(p.absolute())]
        for p in files
        if str(p.absolute()) in by_name
    }


def _tag(tags: Dict[str, Any], name: str) -> Optional[str]:
    for key, value in tags.items():
        if key.rpartition(":")[2] == name and value:
            return str(value)
    return None


def _content_id(tags: Dict[str, Any]) -> Optional[str]:
    # The same tags in the same order as Immich
    return _tag(tags, "ContentIdentifier") or _tag(tags, "MediaGroupUUID")


def _hash_overlay_video(
    path: Path, records: Dict[Path, Dict[str, str]]
) -> Optional[str]:
    """Return the media hash of a video that memoria put an overlay on.

    Args:
        path: The file.
        records: What the files in each folder were made from. Filled when needed.

    Returns:
        The hash, or None if it is another file or its sources aren't known.
    """
    if path.suffix.lower() != ".mkv" or path.stat().st_size == 0:
        return None
    if path.parent not in records:
        records[path.parent] = read_record(path.parent)
    source = records[path.parent].get(path.name, "")
    # Only sources with an overlay have two parts
    return combine("overlay", source) if "+" in source else None


def _hash_media(path: Path, tags: Dict[str, Any]) -> Optional[str]:
    """Return the media hash of a file, or None if it has none.

    Raises:
        Exception: If the file can't be read.
    """
    if path.stat().st_size == 0:
        return None
    suffix = path.suffix.lower()
    with path.open("rb") as f:
        start = f.read(16)
    if start.startswith((b"GIF87a", b"GIF89a")):
        try:
            return _hash_frames(path)
        except Exception as e:
            logger.debug("Could not decode %s: %s", path, e)
            return _hash_file(path)

    data_hash = _tag(tags, "ImageDataHash")
    if data_hash == _NO_DATA:
        data_hash = None
    if data_hash is None:
        if suffix in _HASHED_BY_EXIFTOOL and not tags:
            raise HashingError("ExifTool gave no answer")
        if suffix in _HASHED_BY_EXIFTOOL and not _exiftool_can_hash():
            raise HashingError("this version of ExifTool can't hash media data")
        return _hash_file(path)

    layout = _describe_format(path, start, tags)
    if layout is None:
        return _hash_file(path)
    return combine("data", data_hash, layout)


def combine(kind: str, *parts: Any) -> str:
    """Make one hash of several parts."""
    # The kind keeps hashes of different things apart
    text = json.dumps([kind, *parts], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


_can_hash: Optional[bool] = None


def _exiftool_can_hash() -> bool:
    global _can_hash
    if _can_hash is None:
        done = subprocess.run(
            ["exiftool", "-ver"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        major, _, minor = done.stdout.strip().partition(".")
        _can_hash = (int(major), int(minor or 0)) >= (12, 60)
    return _can_hash


def _hash_file(path: Path) -> Optional[str]:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return None if digest.hexdigest() == _NO_DATA else combine("file", digest.hexdigest())


def _hash_frames(path: Path) -> str:
    """Hash what an animation shows, and for how long."""
    from PIL import Image, ImageSequence

    digest = hashlib.sha256()
    durations = []
    with Image.open(path) as image:
        for frame in ImageSequence.Iterator(image):
            digest.update(frame.convert("RGBA").tobytes())
            durations.append(frame.info.get("duration", 0))
        return combine("frames", digest.hexdigest(), image.size, durations)


def _describe_format(
    path: Path, start: bytes, tags: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Describe what decides how the media data of a file is read.

    Returns:
        Parts for the media hash, or None if ImageDataHash can't be trusted for it.
    """
    if start.startswith(b"\xff\xd8"):
        return describe_jpeg(path)
    if start.startswith(b"\x89PNG"):
        return _describe_png(path)

    is_tiff = start.startswith((b"II", b"MM"))
    found: Dict[str, Any] = {}
    for key, value in tags.items():
        group, _, name = key.rpartition(":")
        if name not in _FORMAT_TAGS or group.startswith(_METADATA_GROUPS):
            continue
        if group.startswith(("IFD", "SubIFD")) and not is_tiff:
            continue
        # Copies can differ in the last digits
        found[key] = _round(value) if name == "MediaDuration" else value
    if is_tiff:
        pages = {key.partition(":")[0] for key in found if key.startswith("IFD")}
        if tags.get("IFD0:PhotometricInterpretation") == 3 or (
            len(pages) > 1 and path.suffix.lower() != ".dng"
        ):
            return None  # The hash covers neither palettes nor further pages
    if start[4:8] == b"ftyp" and path.suffix.lower() in (".heic", ".heif", ".avif"):
        attached = _hash_attached_video(path)
        if attached is None:
            return None
        found["attached"] = attached
    return found


def _round(value: Any) -> Any:
    # ExifTool gives numbers with many digits as text, such as the length of the track
    # that marks the still picture in the video of a Live Photo
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return value
    return round(value, 1)  # Whole numbers stay whole, as in the hashes so far


def describe_jpeg(path: Path) -> Dict[str, Any]:
    """Find the tables of a JPEG, and what follows the picture.

    The end can be the video of a motion photo or a second picture with more light.
    """
    tables = hashlib.sha256()
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        position = 2
        while True:
            marker = _JPEG_MARKER.search(data, position)
            if marker is None:
                return {"tables": tables.hexdigest(), "end": None}  # Cut off
            code = data[marker.end() - 1]
            position = marker.end()
            if code == 0xD9:
                break
            size = struct.unpack(">H", data[position : position + 2])[0]
            # Not APP1 to APP13, APP15 and comments: these hold the metadata
            if code < 0xE0 or code == 0xEE:
                tables.update(bytes([code]) + data[position : position + size])
            position += size
        end = hashlib.sha256()
        for i in range(position, len(data), 1024 * 1024):
            end.update(data[i : i + 1024 * 1024])
        return {"tables": tables.hexdigest(), "end": end.hexdigest()}


def _describe_png(path: Path) -> Dict[str, Any]:
    """Find the size, the colors and the timing of a PNG."""
    parts = hashlib.sha256()
    with path.open("rb") as f:
        f.seek(8)
        while len(header := f.read(8)) == 8:
            size, kind = struct.unpack(">I4s", header)
            if kind in (b"IHDR", b"PLTE", b"tRNS", b"acTL", b"fcTL"):
                parts.update(kind + f.read(size))
                f.seek(4, os.SEEK_CUR)
            else:
                f.seek(size + 4, os.SEEK_CUR)
            if kind == b"IEND":
                break
    return {"parts": parts.hexdigest()}


def _hash_attached_video(path: Path) -> Optional[str]:
    """Hash the video in a HEIC motion photo. None for sequences of pictures."""
    digest = hashlib.sha256()
    size = path.stat().st_size
    with path.open("rb") as f:
        position = 0
        while position + 8 <= size:
            f.seek(position)
            length, kind = struct.unpack(">I4s", f.read(8))
            header = 8
            if length == 1:
                length = struct.unpack(">Q", f.read(8))[0]
                header = 16
            elif length == 0:
                length = size - position
            if length < header:
                raise HashingError("broken box")
            if kind == b"moov":
                return None
            if kind == b"mpvd":
                left = length - header
                while left > 0 and (chunk := f.read(min(left, 1024 * 1024))):
                    digest.update(chunk)
                    left -= len(chunk)
            position += length
    return digest.hexdigest()
