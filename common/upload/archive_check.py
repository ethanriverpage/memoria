"""Check that files are in Immich. Only reads: Immich, the files and the list of uploads."""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Set

from common.files.types import VIDEO_EXTENSIONS
from common.upload.immich_api import ExistingAsset, ImmichAPIClient
from common.upload.media_hash import Media, read_media
from common.upload.memory import UploadMemory, database_path, server_name
from common.upload.new_files import best_asset, checksums, in_batches
from common.upload.pictures import find_pictures

logger = logging.getLogger(__name__)


class AlbumFiles(NamedTuple):
    """Files that were uploaded together.

    Attributes:
        files: The files.
        album: Album they belong to, or None if it isn't known.
    """

    files: List[Path]
    album: Optional[str]


@dataclass
class ArchiveCheck:
    """What Immich has of some files. Every file counts once, apart from the album.

    Attributes:
        found: Files that Immich has, or whose media it has from another backup.
        missing: Files that Immich said it doesn't have.
        in_trash: Files that are only in the trash of Immich.
        unsupported: Files of a type that Immich doesn't take.
        unreadable: Files and folders that could not be read, so nothing is known.
        not_in_album: Files that were found, but are not in their album.
        album_unknown: Files that were found, but could belong to several albums.
    """

    found: int = 0
    missing: List[Path] = field(default_factory=list)
    in_trash: int = 0
    unsupported: int = 0
    unreadable: List[Path] = field(default_factory=list)
    not_in_album: List[Path] = field(default_factory=list)
    album_unknown: int = 0

    @property
    def files(self) -> int:
        """Number of files that were looked at."""
        known = self.found + self.in_trash + self.unsupported
        return known + len(self.missing) + len(self.unreadable)

    def counts(self) -> Dict[str, int]:
        """Return only numbers, without names."""
        return {
            "files": self.files,
            "found": self.found,
            "missing": len(self.missing),
            "in_trash": self.in_trash,
            "unsupported": self.unsupported,
            "unreadable": len(self.unreadable),
            "not_in_album": len(self.not_in_album),
            "album_unknown": self.album_unknown,
        }


class ArchiveChecker:
    """Looks up files in Immich, and changes nothing."""

    def __init__(self, url: str, key: str, threads: int = 4):
        self._url = url
        self._threads = threads
        self._client = ImmichAPIClient(url, key)
        self._extensions: Set[str] = set()

    def check(self, groups: Sequence[AlbumFiles]) -> ArchiveCheck:
        """Look up files.

        Raises:
            ImmichAPIError: If Immich didn't answer for every file. Nothing is guessed.
            sqlite3.Error: If the list of uploads can't be read.
        """
        if not self._extensions:
            self._extensions = set(self._client.get_media_extensions())
        result = ArchiveCheck()
        supported = []
        for group in groups:
            files = [p for p in group.files if p.suffix.lower() in self._extensions]
            result.unsupported += len(group.files) - len(files)
            supported.append(AlbumFiles(files, group.album))

        assets: Dict[Path, ExistingAsset] = {}
        readable: Set[Path] = set()
        every = [path for group in supported for path in group.files]
        for batch in in_batches(every, "Looking for files in Immich"):
            sha1s = checksums(batch, self._threads)
            existing = self._client.find_by_checksum(list(sha1s.values()))
            readable.update(sha1s)
            assets.update((p, existing[s]) for p, s in sha1s.items() if s in existing)

        # Files that were skipped have no copy with their own checksum
        rest = [
            p for p in every if p in readable and (p not in assets or assets[p].is_trashed)
        ]
        media = read_media(rest, self._threads)
        is_known = self._add_remembered(assets, media)
        for group in supported:
            self._add_trashed_videos(group.files, assets, media)

        for path in every:
            asset = assets.get(path)
            if path not in readable:
                result.unreadable.append(path)
            elif asset:
                result.in_trash += asset.is_trashed
                result.found += not asset.is_trashed
            elif is_known and media[path].hash is None and path.stat().st_size:
                # It may have been skipped. Without a hash, nobody can tell
                result.unreadable.append(path)
            else:
                result.missing.append(path)
        for group in supported:
            if group.album is not None:
                result.not_in_album += self._find_outside(group, assets)
            else:
                result.album_unknown += sum(
                    p in assets and not assets[p].is_trashed for p in group.files
                )
        return result

    def _add_remembered(
        self, assets: Dict[Path, ExistingAsset], media: Dict[Path, Media]
    ) -> bool:
        """Find assets with the same media or picture in the list of uploads.

        Returns:
            Whether there is a list.
        """
        if not media or not database_path().exists():
            return False
        account = self._client.get_user_id()
        memory = UploadMemory.open_read_only(
            database_path(), server_name(self._url), account
        )
        try:
            pictures = find_pictures(memory, media, self._threads, store=False)
            remembered = memory.find((m.hash for m in media.values() if m.hash), pictures)
        finally:
            memory.close()
        existing = self._client.find_by_checksum(
            [entry.sha1 for entries in remembered.values() for entry in entries]
        )
        for path, item in media.items():
            entries = remembered.get(item.hash or "", [])
            best = best_asset([assets.get(path), *(existing.get(e.sha1) for e in entries)])
            if best:
                assets[path] = best
        return True

    def _add_trashed_videos(
        self,
        files: Sequence[Path],
        assets: Dict[Path, ExistingAsset],
        media: Dict[Path, Media],
    ) -> None:
        """Count the video of a Live Photo as in the trash if its photo is.

        Such videos are never uploaded, as Immich would hide them behind that photo.
        """
        trashed: Dict[str, ExistingAsset] = {}
        videos: List[Path] = []
        for path in files:
            content_id = media[path].content_id if path in media else None
            if content_id is None:
                continue
            asset = assets.get(path)
            if _is_video(path):
                videos += [] if asset else [path]
            elif asset and asset.is_trashed:
                trashed[content_id] = asset
        videos = [p for p in videos if media[p].content_id in trashed]
        if not videos:
            return
        # Another version of the photo may still be there, and then the video belongs
        # to that one
        present = [p for p in files if not _is_video(p) and p in assets]
        present = [p for p in present if not assets[p].is_trashed]
        others = read_media(present, self._threads)
        for item in others.values():
            trashed.pop(item.content_id or "", None)
        for path in videos:
            asset = trashed.get(media[path].content_id or "")
            if asset:
                assets[path] = asset

    def _find_outside(
        self, group: AlbumFiles, assets: Dict[Path, ExistingAsset]
    ) -> List[Path]:
        """List the files that Immich has, but not in their album."""
        found = [p for p in group.files if p in assets and not assets[p].is_trashed]
        if not found:
            return []
        inside = self._client.get_album_asset_ids(group.album or "")
        outside = [p for p in found if assets[p].id not in inside]

        def is_hidden(path: Path) -> bool:
            # The video of a Live Photo is shown by its photo, never by itself
            if not _is_video(path):
                return False
            asset = self._client.get_asset(assets[path].id)
            return asset.get("visibility") == "hidden" or not asset.get("isVisible", True)

        with ThreadPoolExecutor(4) as executor:
            hidden = executor.map(is_hidden, outside)
            return [path for path, skip in zip(outside, hidden) if not skip]


def _is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS
