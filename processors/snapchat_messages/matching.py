"""Finish the cases where it wasn't clear which overlay belongs to which video.

The processor copies them to issues/needs_matching, and writes the videos without an
overlay. Once somebody has chosen, the video with its overlay takes the place of the
plain one, and the case is deleted. The original video stays in it as a second track.
"""

import json
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from common.files.naming import FilenameGenerator
from common.files.timestamps import update_file_timestamps
from common.files.types import MediaType, get_media_type
from common.files.written import Source, WrittenFiles, same_source
from common.media.overlay import (
    OverlayProcessingError,
    find_visible_part,
    open_overlay_image,
)
from common.text.parse import parse_timestamp_flexible
from processors.snapchat_messages.processor import embed_video_overlay

logger = logging.getLogger(__name__)

CASES = Path("issues") / "needs_matching"


class MatchError(Exception):
    """A video couldn't get its overlay. Nothing was changed."""


class OverlayCase(NamedTuple):
    """Videos of a message and the overlays that can belong to them.

    Attributes:
        folders: Its folders. There is one for each chat that got the same videos.
        output: Folder with the processed files.
        username: Whose export it is.
        messages: The message in each chat.
        videos: The videos that are still there.
        overlays: The overlays that are still there and show something.
        contexts: For each video, all messages it was sent with.
    """

    folders: Tuple[Path, ...]
    output: Path
    username: str
    messages: Tuple[Dict[str, Any], ...]
    videos: Tuple[Path, ...]
    overlays: Tuple[Path, ...]
    contexts: Tuple[Dict[str, Any], ...]


def find_cases(output: Path) -> List[OverlayCase]:
    """Return all cases anywhere in an output folder that can be decided, oldest first."""
    groups: Dict[Any, List[OverlayCase]] = {}
    for folder in _case_folders(output):
        case = _read_case(folder)
        if case:
            names = (
                frozenset(p.name for p in case.videos),
                frozenset(p.name for p in case.overlays),
            )
            groups.setdefault((case.output, names), []).append(case)
    cases = [_merge(group) for group in groups.values()]
    return sorted(cases, key=lambda c: (str(c.messages[0].get("created")), c.folders))


def apply_matches(case: OverlayCase, chosen: Sequence[Optional[int]]) -> List[Path]:
    """Put the chosen overlays on the videos, and delete the case.

    Args:
        case: From find_cases().
        chosen: For each video, the position of its overlay, or None if it has none.
            Several videos can have the same one, such as two copies of a video.

    Returns:
        The new files.

    Raises:
        MatchError: If an overlay can't be added. The case and the output stay as
            they were.
    """
    pairs = [
        (video, case.overlays[number], context)
        for video, number, context in zip(case.videos, chosen, case.contexts)
        if number is not None
    ]
    written = []
    # On the same drive as the output, and where uploads don't look
    with tempfile.TemporaryDirectory(dir=case.output / CASES, prefix=".") as folder:
        made = []
        for number, (video, overlay, context) in enumerate(pairs):
            path = Path(folder) / f"{number}.mkv"
            _embed(video, overlay, path, context, case.username)
            made.append(path)
        for path, (video, overlay, context) in zip(made, pairs):
            written.append(_put_in_place(path, video, overlay, context, case))

    for case_folder in case.folders:
        shutil.rmtree(case_folder)
    for parent in (case.output / CASES, case.output / "issues"):
        try:
            parent.rmdir()
        except OSError:
            break  # There is something else in it
    return written


def _embed(
    video: Path, overlay: Path, path: Path, context: Dict[str, Any], username: str
) -> None:
    try:
        done = embed_video_overlay(video, overlay, path, context, username, video.name)
    except OverlayProcessingError as error:
        raise MatchError(str(error)) from error
    if not done or not path.is_file():
        raise MatchError(f"{video.name} could not be written")
    update_file_timestamps(path, _date(context))


def _put_in_place(
    path: Path,
    video: Path,
    overlay: Path,
    context: Dict[str, Any],
    case: OverlayCase,
) -> Path:
    """Move a new file to the output, instead of the one without overlay."""
    source = Source(video, overlay=overlay)
    names = FilenameGenerator(
        "snap", case.username, service="msgs", output_dir=case.output
    )
    assert names.written
    plain = _find_plain(names.written, video, _date(context))
    name = f"{plain.stem}.mkv" if plain else ""
    if not plain or not names.reserve(name, source):
        name = names.generate(_date(context), ".mkv", source=source)
    names.save_sources()
    target = case.output / name
    os.replace(path, target)
    if plain:
        plain.unlink()
    return target


def _find_plain(written: WrittenFiles, video: Path, date: Any) -> Optional[Path]:
    """Return the file that the processor made of a video, if that is certain."""

    time = parse_timestamp_flexible(date)
    if time is None:
        return None
    day = f"-{time.strftime('%Y%m%d')}"
    found = [written.folder / name for name in written.recorded_names(Source(video))]
    if len(found) > 1:
        # The same video was sent several times
        found = [path for path in found if day in path.stem]
    if not found:
        # Older versions didn't record where their files came from
        found = [
            path
            for path in sorted(written.folder.iterdir())
            if day in path.stem
            and path.suffix.lower() != ".mkv"
            and get_media_type(path) == MediaType.VIDEO
            and same_source(path, video)
        ]
    return found[0] if len(found) == 1 else None


def _date(context: Dict[str, Any]) -> Any:
    return context.get("primary_created", context.get("created"))


def _case_folders(output: Path) -> Iterator[Path]:
    for folder, folders, _ in os.walk(output):
        path = Path(folder)
        if path.name == "issues":
            folders[:] = [n for n in folders if n == CASES.name]
        elif path.parts[-2:] == CASES.parts:
            yield from (path / name for name in sorted(folders) if name[0] != ".")
            folders.clear()


def _read_case(folder: Path) -> Optional[OverlayCase]:
    """Read a case. None if there is nothing to decide, or it can't be read."""
    try:
        info = json.loads((folder / "match_info.json").read_text(encoding="utf-8"))
        message = dict(info["message_metadata"])
        videos = [
            (path, item.get("message"))
            for item in info["media_files"]
            if (path := _file_in(folder / "media", item["filename"]))
        ]
        overlays = [
            path
            for item in info["overlays"]
            if (path := _file_in(folder / "overlays", item["filename"]))
            and not _is_blank(path)
        ]
        username = str(info["export_username"])
        if username == "unknown" and folder.parents[2].name == "messages":
            # Older versions didn't know it, but the output is in username/messages
            username = folder.parents[3].name
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("An overlay case can't be read")
        return None
    if not videos or not overlays:
        return None
    return OverlayCase(
        folders=(folder,),
        output=folder.parents[2],
        username=username,
        messages=(message,),
        videos=tuple(path for path, _ in videos),
        overlays=tuple(overlays),
        contexts=tuple(context or message for _, context in videos),
    )


def _file_in(folder: Path, name: str) -> Optional[Path]:
    """Return a file of a case, but nothing outside its folder."""
    path = folder / name
    is_inside = Path(name).name == name and not path.is_symlink()
    return path if is_inside and path.is_file() else None


def _is_blank(overlay: Path) -> bool:
    """Whether an overlay is only transparent, as some in the exports are."""
    try:
        with open_overlay_image(overlay) as image:
            return find_visible_part(image) is None
    except Exception:  # Damaged in some way. Not for this function to decide
        return False


def _merge(cases: List[OverlayCase]) -> OverlayCase:
    """Combine cases with the same files, which were sent to several chats at once."""
    first = cases[0]
    if len(cases) == 1:
        return first
    messages = tuple(message for case in cases for message in case.messages)
    together = {"messages": list(messages), "primary_created": messages[0]["created"]}
    return first._replace(
        folders=tuple(folder for case in cases for folder in case.folders),
        messages=messages,
        # Output of older versions has only the message of each case
        contexts=tuple(
            together if context is first.messages[0] else context
            for context in first.contexts
        ),
    )
