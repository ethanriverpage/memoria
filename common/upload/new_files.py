"""Upload only the files whose media isn't in Immich yet.

Overlapping backups contain the same photos with different details. This finds out
which media Immich has, uploads the rest, and adds what was there already to the album.

Immich has the last word: remembered uploads are looked up in Immich before a file is
skipped, and files only count as uploaded once Immich confirms that it has them.
"""

import logging
import os
import shutil
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from common.files.types import VIDEO_EXTENSIONS
from common.output.progress import progress_bar
from common.upload.immich_api import (
    CHECK_BATCH_SIZE,
    ExistingAsset,
    ImmichAPIClient,
    ImmichAPIError,
)
from common.upload.caption_store import CaptionStore
from common.upload.combine import improve
from common.upload.details import Details, is_ready, read_details
from common.upload.media_hash import PHASE_UPLOAD, Media, read_media
from common.upload.memory import Confirmed, UploadMemory, database_path, server_name
from common.upload.pictures import find_pictures
from common.upload.platform_tagging import immich_checksum

logger = logging.getLogger(__name__)

# How long to wait in all for Immich to read the files that it just got
_DETAILS_TIMEOUT = 60


@dataclass
class UploadCounts:
    """What became of the files of an album.

    Attributes:
        new: Files that were uploaded and confirmed.
        already_uploaded: Files whose media was in Immich already, or is in another
            file of the same upload.
        in_trash: Files whose media is in the trash of Immich.
        unsupported: Files of a type that Immich doesn't take.
        failed: Files that didn't arrive in Immich.
    """

    new: int = 0
    already_uploaded: int = 0
    in_trash: int = 0
    unsupported: int = 0
    failed: int = 0


@dataclass
class UploadOutcome:
    """How the upload of an album went.

    Attributes:
        returncode: 0 if every file is in Immich and in the album.
        counts: What became of the files.
        assets: Asset of each file, for tagging.
        details_failed: Assets that may lack a caption or the exact time from another
            copy, as Immich didn't take it.
    """

    returncode: int
    counts: UploadCounts
    assets: Dict[Path, str] = field(default_factory=dict)
    details_failed: int = 0


@dataclass
class _Group:
    """Files that show the same, and the asset that Immich has for it."""

    files: List[Path]
    media: Media
    asset: Optional[ExistingAsset] = None

    @property
    def is_video(self) -> bool:
        return self.files[0].suffix.lower() in VIDEO_EXTENSIONS

    def is_half(self, *, video: bool) -> bool:
        """Whether this is the video, or the photo, of a Live Photo."""
        return self.media.content_id is not None and self.is_video == video


def in_batches(files: Sequence[Path], description: str) -> Iterator[Sequence[Path]]:
    """Split files into batches of the size that Immich takes. Reports the progress."""
    bar = progress_bar(range(len(files)), PHASE_UPLOAD, description, len(files))
    for start in range(0, len(files), CHECK_BATCH_SIZE):
        batch = files[start : start + CHECK_BATCH_SIZE]
        yield batch
        for _ in batch:
            next(bar)
    bar.close()


def checksums(files: Sequence[Path], threads: int) -> Dict[Path, str]:
    """Return the SHA-1 of files in base64. Files that can't be read are missing."""
    with ThreadPoolExecutor(max(1, min(threads, 8))) as executor:
        found = zip(files, executor.map(immich_checksum, files))
        return {path: sha1 for path, sha1 in found if sha1}


def open_memory(client: ImmichAPIClient, url: str) -> UploadMemory:
    """Open the memory for the account that the client uses."""
    return UploadMemory(database_path(), server_name(url), client.get_user_id())


class NewFileUploader:
    """Uploads albums without the files that Immich already has."""

    def __init__(self, url: str, key: str, threads: int = 4):
        self._url = url
        self._threads = threads
        self._client = ImmichAPIClient(url, key)

    def upload(
        self,
        files: Sequence[Path],
        root: Path,
        album: str,
        send: Callable[..., int],
        on_start: Callable[[], None],
        **kwargs: Any,
    ) -> UploadOutcome:
        """Upload the new files of a folder, and put all of them into an album.

        Args:
            files: Files to have in Immich.
            root: Folder that they are in. Nothing in it is changed.
            album: Album name.
            send: common.upload.immich.upload(), or something like it.
            on_start: Called once it is known what to upload.
            **kwargs: Passed on to send.

        Raises:
            ImmichAPIError: If Immich can't say what it has. Nothing is guessed.
            OSError, sqlite3.Error: If the memory can't be used.
        """
        extensions = set(self._client.get_media_extensions())
        supported = [p for p in files if p.suffix.lower() in extensions]
        counts = UploadCounts(unsupported=len(files) - len(supported))
        if not supported:
            on_start()
            return UploadOutcome(0, counts)

        media = read_media(supported, self._threads)
        memory = open_memory(self._client, self._url)
        try:
            with memory.exclusive():
                groups = self._look_up(memory, supported, media)
                on_start()
                return self._bring_in(
                    memory, groups, counts, root, album, send, kwargs
                )
        finally:
            memory.close()

    def _look_up(
        self, memory: UploadMemory, files: Sequence[Path], media: Dict[Path, Media]
    ) -> List[_Group]:
        """Group files by what they show, and find out which of it Immich has."""
        pictures = find_pictures(memory, media, self._threads)
        by_content: Dict[str, _Group] = {}
        unknown: List[Path] = []
        for path in files:
            media_hash = media[path].hash
            if media_hash is None:
                unknown.append(path)
                continue
            content = pictures.get(media_hash, media_hash)
            group = by_content.setdefault(content, _Group([], media[path]))
            group.files.append(path)

        hashes = {
            content: list(dict.fromkeys(media[path].hash or "" for path in group.files))
            for content, group in by_content.items()
        }
        remembered = memory.find((h for some in hashes.values() for h in some), pictures)
        existing = self._client.find_by_checksum(
            [entry.sha1 for entries in remembered.values() for entry in entries]
        )
        confirmed: List[Confirmed] = []
        for content, group in by_content.items():
            entries = [e for h in hashes[content] for e in remembered.get(h, [])]
            for sha1, asset_id, media_hash in dict.fromkeys(entries):
                asset = existing.get(sha1)
                if asset and asset.id != asset_id:
                    confirmed.append(Confirmed(media_hash, sha1, asset.id))
            group.asset = best_asset(existing.get(e.sha1) for e in entries)

        # Uploaded before there was a memory, or not at all
        missing = [group for group in by_content.values() if group.asset is None]
        rest = [path for group in missing for path in group.files] + unknown
        sha1s = checksums(rest, self._threads)
        existing = self._client.find_by_checksum(list(sha1s.values()))
        for group in missing:
            own = {sha1s[path]: path for path in group.files if path in sha1s}
            group.asset = best_asset(existing.get(sha1) for sha1 in own)
            confirmed += [
                Confirmed(media[path].hash or "", sha1, existing[sha1].id)
                for sha1, path in own.items()
                if sha1 in existing
            ]
        memory.remember(confirmed, uploaded_now=False)

        # Only the same file is the same media here
        by_sha1: Dict[Any, _Group] = {}
        for path in unknown:
            sha1 = sha1s.get(path)
            group = by_sha1.setdefault(sha1 or path, _Group([], media[path]))
            group.files.append(path)
            group.asset = existing.get(sha1) if sha1 else None
        return [*by_content.values(), *by_sha1.values()]

    def _bring_in(
        self,
        memory: UploadMemory,
        groups: List[_Group],
        counts: UploadCounts,
        root: Path,
        album: str,
        send: Callable[..., int],
        kwargs: Dict[str, Any],
    ) -> UploadOutcome:
        thrown_away = _thrown_away_live_photos(groups)
        present: List[_Group] = []
        new: List[_Group] = []
        for group in groups:
            if (group.asset and group.asset.is_trashed) or (
                group.is_half(video=True) and group.media.content_id in thrown_away
            ):
                counts.in_trash += len(group.files)
            elif group.asset:
                counts.already_uploaded += len(group.files)
                present.append(group)
            else:
                new.append(group)

        # Files that aren't uploaded can still say more than what is in Immich
        copies = [(group, group.files) for group in present]
        copies += [(group, group.files[1:]) for group in new if len(group.files) > 1]
        returncode = self._send(memory, new, root, send, kwargs) if new else 0
        for group in new:
            if group.asset:
                counts.new += 1
                counts.already_uploaded += len(group.files) - 1
                present.append(group)
            else:
                counts.failed += len(group.files)

        shown = self._without_hidden_videos(present)
        assets = {
            path: group.asset.id for group in shown if group.asset for path in group.files
        }
        # The command line tool could do this, but it would add hidden videos as well
        self._client.add_to_album(album, list(dict.fromkeys(assets.values())))
        if counts.failed:
            logger.error("%d file(s) did not arrive in Immich", counts.failed)
            returncode = returncode or 1
        visible = {id(group) for group in shown}
        store = memory.open_captions()
        try:
            details_failed = self._add_details(
                [(g.asset.id, files) for g, files in copies if g.asset and id(g) in visible],
                store,
            )
        finally:
            if store:
                store.close()
        return UploadOutcome(returncode, counts, assets, details_failed)

    def _add_details(
        self, copies: Sequence[Tuple[str, List[Path]]], store: Optional[CaptionStore]
    ) -> int:
        """Give assets the captions and the exact time that only other copies have.

        Args:
            copies: Asset IDs, each with files that weren't uploaded because of it.
            store: The original captions, if memoria captions changed any.

        Returns:
            Number of assets for which this didn't work. Their photos are in Immich, so
            the upload is complete without it.
        """
        details = read_details([path for _, files in copies for path in files])
        deadline = time.monotonic() + _DETAILS_TIMEOUT

        def add(copy: Tuple[str, List[Path]]) -> bool:
            asset_id, files = copy
            known: List[Details] = [details[p] for p in files if p in details]
            if not any(known_one.description or known_one.taken for known_one in known):
                return True
            try:
                asset = self._client.get_asset(asset_id)
                while "exifInfo" in asset and not is_ready(asset):
                    # What is changed now could be lost when Immich reads the file
                    if time.monotonic() > deadline:
                        return False
                    time.sleep(1)
                    asset = self._client.get_asset(asset_id)
                if "exifInfo" not in asset:
                    return True
                changes = improve(asset, known, store)
                if changes:
                    self._client.update_asset(asset_id, changes)
                return True
            except ImmichAPIError as e:
                logger.debug("Could not add details to %s: %s", asset_id, e.status_code)
                return False

        with ThreadPoolExecutor(4) as executor:
            failed = sum(not done for done in executor.map(add, copies))
        if failed:
            logger.warning(
                "%d photo(s) or video(s) may lack a caption or the exact time from "
                "another copy. Upload again later to add them.",
                failed,
            )
        return failed

    def _without_hidden_videos(self, groups: Sequence[_Group]) -> List[_Group]:
        """Leave out the videos that Immich shows as part of a Live Photo.

        In an album or with a tag of their own, they would show up a second time.
        """
        photos = {g.media.content_id for g in groups if g.is_half(video=False)}

        def is_shown(group: _Group) -> bool:
            if not group.is_half(video=True):
                return True
            if group.media.content_id in photos:
                return False
            # Its photo can be from another folder
            asset = self._client.get_asset(group.asset.id if group.asset else "")
            return asset.get("visibility") != "hidden" and asset.get("isVisible", True)

        with ThreadPoolExecutor(4) as executor:
            shown = executor.map(is_shown, groups)
            return [group for group, visible in zip(groups, shown) if visible]

    def _send(
        self,
        memory: UploadMemory,
        groups: List[_Group],
        root: Path,
        send: Callable[..., int],
        kwargs: Dict[str, Any],
    ) -> int:
        """Upload one file of each group, and set the asset of those that arrived."""
        chosen = {group.files[0]: group for group in groups}
        sha1s = checksums(list(chosen), self._threads)
        memory.start_uploading(
            (group.media.hash, sha1s[path])
            for path, group in chosen.items()
            if group.media.hash and path in sha1s
        )
        with tempfile.TemporaryDirectory(prefix="memoria-upload-") as folder:
            for path in chosen:
                name = path.relative_to(root) if path != root else Path(path.name)
                link = Path(folder) / name
                link.parent.mkdir(parents=True, exist_ok=True)
                _link(path.resolve(), link)
            # The files were chosen already
            returncode = send(path=folder, album=None, ignore_patterns=[], **kwargs)

        existing = self._client.find_by_checksum(list(sha1s.values()))
        confirmed = []
        for path, group in chosen.items():
            sha1 = sha1s.get(path)
            group.asset = existing.get(sha1) if sha1 else None
            if group.asset and sha1 and group.media.hash:
                confirmed.append(Confirmed(group.media.hash, sha1, group.asset.id))
        memory.remember(confirmed, uploaded_now=True)
        return returncode


def best_asset(assets: Any) -> Optional[ExistingAsset]:
    """Choose the asset that counts: one in the trash only if there is no other."""
    found = [asset for asset in assets if asset]
    return min(found, key=lambda asset: asset.is_trashed) if found else None


def _thrown_away_live_photos(groups: Sequence[_Group]) -> Set[Optional[str]]:
    """Find Live Photos whose photo is only in the trash.

    Immich would hide their video behind the photo in the trash.
    """
    photos: Dict[Optional[str], List[bool]] = defaultdict(list)
    for group in groups:
        if group.is_half(video=False):
            photos[group.media.content_id].append(
                group.asset is not None and group.asset.is_trashed
            )
    return {content_id for content_id, trashed in photos.items() if all(trashed)}


def _link(target: Path, link: Path) -> None:
    """Make a file available in another folder, without a copy if possible."""
    for make in (os.symlink, os.link, shutil.copy2):
        try:
            make(target, link)
            return
        except OSError as e:
            error = e
    raise error
