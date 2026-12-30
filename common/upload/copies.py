"""Find copies of the same photo or video in Immich, and move the extra ones to the trash.

Only exact copies from the same minute count. Before a copy is moved, the one that stays
gets its albums, tags and captions, and Immich has to confirm that it still has it.
"""

import hashlib
import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from common.upload.caption_store import CaptionStore
from common.upload.combine import improve
from common.upload.details import (
    Details,
    asset_times,
    can_merge,
    get_description,
    is_ready,
    merge_descriptions,
)
from common.upload.immich_api import ImmichAPIClient, ImmichAPIError
from common.upload.media_hash import Media, read_media
from common.upload.memory import Confirmed, UploadMemory
from common.upload.new_files import checksums, in_batches
from common.upload.pictures import find_pictures

logger = logging.getLogger(__name__)

_THREADS = 4
_CAMERA = (
    "make",
    "model",
    "lensModel",
    "fNumber",
    "focalLength",
    "iso",
    "exposureTime",
)


class TrashOffError(ImmichAPIError):
    """The server has no trash, so copies would be gone for good."""


@dataclass
class CopySet:
    """An asset, and exact copies of it that can go."""

    keep: Dict[str, Any]
    extra: List[Dict[str, Any]]


@dataclass
class CopySearch:
    """What was found.

    Attributes:
        files: Files that were looked at.
        in_immich: How many of them Immich has, outside of its trash.
        sets: Copies that can be moved to the trash.
        left: Number of copies that stay, by reason: other_time, live_photo, marked
            (favorites, archived, stacked, edited or rated photos), other_details (that
            would be lost) or not_ready (Immich hasn't read the files yet).
    """

    files: int = 0
    in_immich: int = 0
    sets: List[CopySet] = field(default_factory=list)
    left: Dict[str, int] = field(default_factory=lambda: defaultdict(int))

    @property
    def extra(self) -> int:
        """Number of copies that can be moved to the trash."""
        return sum(len(copies.extra) for copies in self.sets)


def find_copies(
    client: ImmichAPIClient, memory: UploadMemory, files: Sequence[Path], threads: int
) -> CopySearch:
    """Find copies in Immich, by the files that were uploaded. Changes nothing there.

    What is found out about the files is remembered for later uploads.

    Raises:
        ImmichAPIError: If Immich didn't answer completely.
    """
    search = CopySearch(files=len(files))
    paths: Dict[str, Path] = {}
    media: Dict[Path, Media] = {}
    for batch in in_batches(files, "Looking for files in Immich"):
        sha1s = checksums(batch, threads)
        existing = client.find_by_checksum(list(sha1s.values()))
        uploaded = [p for p in batch if sha1s.get(p) in existing]
        found = read_media(uploaded, threads, show_progress=False)
        memory.remember(
            [
                Confirmed(item.hash, sha1s[p], existing[sha1s[p]].id)
                for p, item in found.items()
                if item.hash
            ],
            uploaded_now=False,
        )
        for path in uploaded:
            asset = existing[sha1s[path]]
            if not asset.is_trashed:
                search.in_immich += 1
                paths.setdefault(asset.id, path)
                media[path] = found[path]

    pictures = find_pictures(memory, media, threads)
    same: Dict[str, List[str]] = defaultdict(list)
    for asset_id, path in paths.items():
        media_hash = media[path].hash
        if media_hash:
            same[pictures.get(media_hash, media_hash)].append(asset_id)
    groups = [ids for ids in same.values() if len(ids) > 1]
    with ThreadPoolExecutor(_THREADS) as executor:
        assets = {
            asset["id"]: asset
            for asset in executor.map(
                client.get_asset, (i for ids in groups for i in ids)
            )
        }
    for ids in groups:
        _judge([assets[i] for i in ids], paths, media, search)
    return search


def _judge(
    assets: List[Dict[str, Any]],
    paths: Dict[str, Path],
    media: Dict[Path, Media],
    search: CopySearch,
) -> None:
    """Decide which of the assets with the same picture or video can go."""
    minutes: Dict[Optional[datetime], List[Dict[str, Any]]] = defaultdict(list)
    for asset in assets:
        times = asset_times(asset)
        if not is_ready(asset) or not times:
            search.left["not_ready"] += 1
        else:
            minutes[times[1].replace(second=0, microsecond=0)].append(asset)
    search.left["other_time"] += max(0, len(minutes) - 1)
    for some in minutes.values():
        some.sort(key=_worth, reverse=True)
        keep, extra = some[0], []
        for asset in some[1:]:
            reason = _reason_to_stay(keep, asset, paths, media)
            if reason:
                search.left[reason] += 1
            else:
                extra.append(asset)
        if extra:
            search.sets.append(CopySet(keep, extra))


def _worth(asset: Dict[str, Any]) -> Tuple[Any, ...]:
    """Sort key: the asset that has more to lose is higher."""
    exif = asset["exifInfo"]
    times = asset_times(asset)
    return (
        bool(asset.get("livePhotoVideoId")),
        bool(asset.get("isFavorite")),
        exif.get("latitude") is not None,
        sum(exif.get(name) is not None for name in _CAMERA),
        bool(times and (times[1].second or times[1].microsecond)),
        len(get_description(asset)),
        # The same choice every time, so that the numbers of a preview stay the same
        asset["id"],
    )


def _reason_to_stay(
    keep: Dict[str, Any],
    asset: Dict[str, Any],
    paths: Dict[str, Path],
    media: Dict[Path, Media],
) -> Optional[str]:
    files = [paths[a["id"]] for a in (keep, asset)]
    if any(a.get("livePhotoVideoId") for a in (keep, asset)) or any(
        media[p].content_id for p in files
    ):
        return "live_photo"
    if (
        asset.get("isFavorite")
        or asset.get("stack")
        or asset.get("isEdited")
        or keep.get("isEdited")
        or asset["exifInfo"].get("rating")
        or any(a.get("visibility", "timeline") != "timeline" for a in (keep, asset))
        or asset.get("isArchived")
        or keep.get("isArchived")
    ):
        return "marked"
    ours, theirs = keep["exifInfo"], asset["exifInfo"]
    same_place = ("latitude", "longitude", *_CAMERA)
    if (
        any(
            theirs.get(n) is not None and theirs.get(n) != ours.get(n)
            for n in same_place
        )
        or str(ours.get("orientation") or 1) != str(theirs.get("orientation") or 1)
        or not (can_merge(get_description(keep)) and can_merge(get_description(asset)))
        or _color_profile(files[0]) != _color_profile(files[1])
    ):
        return "other_details"
    return None


def _color_profile(path: Path) -> Optional[str]:
    """Return what decides how the colors of a photo look. None if there is nothing."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            profile = image.info.get("icc_profile")
    except Exception:  # Videos, and types that Pillow can't read
        return None
    return hashlib.sha256(profile).hexdigest() if profile else None


def move_copies_to_trash(
    client: ImmichAPIClient,
    sets: Iterable[CopySet],
    store: Optional[CaptionStore] = None,
) -> int:
    """Move copies to the trash, after the asset that stays got what only they have.

    Args:
        client: The client. Its server must have a trash.
        sets: From find_copies().
        store: The original captions, if memoria captions changed any.

    Returns:
        Number of copies that Immich confirmed to be in its trash. If something fails
        for a set, all of its copies stay where they are.

    Raises:
        TrashOffError: If the server has no trash.
    """
    if not client.has_trash():
        raise TrashOffError("The trash is turned off, so copies would be gone for good")
    with ThreadPoolExecutor(_THREADS) as executor:
        return sum(executor.map(lambda copies: _move(client, copies, store), sets))


def _move(
    client: ImmichAPIClient, copies: CopySet, store: Optional[CaptionStore]
) -> int:
    keep_id = copies.keep["id"]
    ids = [asset["id"] for asset in copies.extra]
    try:
        albums = {album for i in ids for album in client.find_albums_of(i)}
        for album in sorted(albums - set(client.find_albums_of(keep_id))):
            client.add_to_album_id(album, [keep_id])
        tags = {tag["id"] for asset in copies.extra for tag in asset.get("tags") or []}
        for tag in sorted(tags - {tag["id"] for tag in copies.keep.get("tags") or []}):
            client.tag_assets(tag, [keep_id])
        times = [asset_times(asset) for asset in copies.extra]
        exact = [Details(taken=t[1].replace(microsecond=0)) for t in times if t]
        changes = improve(copies.keep, exact, store, copies.extra)
        description = changes.get("description", get_description(copies.keep))
        if changes:
            client.update_asset(keep_id, changes)

        kept = client.get_asset(keep_id)
        saved = get_description(kept)
        if (
            kept.get("isTrashed")
            or not albums <= set(client.find_albums_of(keep_id))
            or merge_descriptions(saved, [description]) != saved
        ):
            logger.debug("%s isn't complete, so its copies stay", keep_id)
            return 0
        client.trash_assets(ids)
        return sum(bool(client.get_asset(i).get("isTrashed")) for i in ids)
    except ImmichAPIError as e:
        logger.debug("The copies of %s stay: %s", keep_id, e.status_code)
        return 0
