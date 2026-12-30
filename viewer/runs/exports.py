"""The exports that runs can process."""

import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

from common.files.types import ALL_EXTENSIONS
from common.preprocess import snapchat_zips
from common.runs.registry import load_all_processors
from common.upload.targets import possible_albums
from processors.base import ProcessorBase
from processors.registry import ProcessorRegistry

logger = logging.getLogger(__name__)

# The export only has links to the files, which are downloaded by a run
_DOWNLOADED = {"Discord"}


class ExportError(Exception):
    """An export can't be used. The message is meant for the user."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class ExportFolder:
    """A folder with exports, which are addressed by name only."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self._registry: Optional[ProcessorRegistry] = None
        self._lock = threading.Lock()

    def is_available(self) -> bool:
        return self.root.is_dir()

    def names(self) -> List[str]:
        """List the exports. Hidden folders and links to elsewhere are left out."""
        try:
            with os.scandir(self.root) as entries:
                return sorted(e.name for e in entries if self._is_export(e))
        except OSError:
            return []

    def resolve(self, name: str) -> Path:
        """Return the folder of an export.

        Raises:
            ExportError: If there is none with this name, or if it or something in it
                links to a place outside the folder with the exports
        """
        # Comparing with the real names means that a name can never be a path
        if name not in self.names():
            raise ExportError(
                "EXPORT_NOT_FOUND", "There is no export with this name anymore."
            )
        path = self.root / name
        if self._has_outside_link(path):
            raise ExportError(
                "EXPORT_LINKS_OUTSIDE",
                "This export contains links to files outside the exports folder. "
                "Replace the links with the files, then try again.",
            )
        return path

    @staticmethod
    def size(path: Path) -> int:
        """Return how many bytes the files of an export have."""
        size = 0
        for folder, _, files in os.walk(path):
            for name in files:
                try:
                    size += os.stat(os.path.join(folder, name)).st_size
                except OSError:  # Such as a link to a file that is gone
                    continue
        return size

    @staticmethod
    def unpacked_size(path: Path) -> int:
        """Return how many bytes the zips of an export need while a run reads them."""
        return snapchat_zips.unpacked_size(path)

    def describe(self, path: Path) -> Dict[str, Any]:
        """Return what can be done with an export. Large ones take a while.

        Returns:
            Names of the processors that recognize it, the albums that can receive its
            files, and whether it has_media to process. Empty if nothing recognizes it.
        """
        processors = self._detect(path)
        if not processors:
            return {}
        names = [p.get_name() for p in processors]
        return {
            "processors": names,
            "albums": self._list_albums(processors, path),
            "has_media": not _DOWNLOADED.isdisjoint(names) or self._find_media(path),
        }

    @staticmethod
    def _find_media(path: Path) -> bool:
        for folder, _, files in os.walk(path):
            if any(
                os.path.splitext(name)[1].lower() in ALL_EXTENSIONS for name in files
            ):
                return True
            # Attachments can have any name, and zips are only looked into by a run
            if files and os.path.basename(folder) == "Attachments":
                return True
        return snapchat_zips.has_messages(path) or snapchat_zips.has_memories(path)

    def albums(self, name: str) -> List[str]:
        """List the albums that can receive files of an export."""
        path = self.root / name
        return self._list_albums(self._detect(path), path)

    @staticmethod
    def _list_albums(processors: List[Type[ProcessorBase]], path: Path) -> List[str]:
        found = [a for p in processors for a in possible_albums(p, str(path))]
        return list(dict.fromkeys(found))

    def _detect(self, path: Path) -> List[Type[ProcessorBase]]:
        with self._lock:
            if self._registry is None:
                registry = ProcessorRegistry()
                load_all_processors(registry, quiet=True)
                self._registry = registry
            return self._registry.detect_all(path)

    def _is_export(self, entry: os.DirEntry) -> bool:
        # Names with control characters can't be shown or sent
        if entry.name.startswith(".") or not entry.name.isprintable():
            return False
        try:
            return entry.is_dir() and self._is_inside(Path(entry.path))
        except OSError:  # Such as a link to itself
            return False

    def _is_inside(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):  # Such as a link to itself
            return False
        return self.root in resolved.parents

    def _has_outside_link(self, path: Path) -> bool:
        def fail(error: OSError) -> None:
            raise error

        try:
            for folder, folders, files in os.walk(path, onerror=fail):
                for entry in folders + files:
                    item = Path(folder, entry)
                    if item.is_symlink() and not self._is_inside(item):
                        return True
        except OSError:
            raise ExportError(
                "EXPORT_NOT_READABLE",
                "Some folders of this export can't be read. Check their permissions.",
            ) from None
        return False
