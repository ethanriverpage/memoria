"""The exports that runs can process."""

import logging
import os
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Type

from common.files.types import ALL_EXTENSIONS
from common.preprocess import snapchat_zips
from common.runs.registry import load_all_processors
from common.upload.targets import possible_albums
from processors.base import ProcessorBase
from processors.registry import ProcessorRegistry

logger = logging.getLogger(__name__)

_DETECTION_SECONDS = 300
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
        self._detected: Dict[str, Tuple[float, int, List[Type[ProcessorBase]]]] = {}
        self._media: Dict[str, Tuple[float, bool]] = {}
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

    def processors(self, name: str, refresh: bool = False) -> List[str]:
        """List the processors that recognize an export.

        Args:
            name: The export.
            refresh: Look again, also if it seems to be the same.
        """
        if refresh:
            with self._lock:
                self._detected.pop(name, None)
        return [p.get_name() for p in self._detect(name)]

    def has_media(self, name: str) -> bool:
        """Whether there is something to process in an export."""
        processors = self._detect(name)
        with self._lock:
            known = self._detected.get(name)
            if known and name in self._media and self._media[name][0] == known[0]:
                return self._media[name][1]
        found = bool(processors) and (
            any(p.get_name() in _DOWNLOADED for p in processors)
            or self._find_media(self.root / name)
        )
        if known:
            with self._lock:
                self._media[name] = (known[0], found)
        return found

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
        path = str(self.root / name)
        found = [a for p in self._detect(name) for a in possible_albums(p, path)]
        return list(dict.fromkeys(found))

    def _detect(self, name: str) -> List[Type[ProcessorBase]]:
        path = self.root / name
        try:
            changed = path.stat().st_mtime_ns
        except OSError:
            return []
        with self._lock:
            known = self._detected.get(name)
            now = time.monotonic()
            if known and known[1] == changed and now - known[0] < _DETECTION_SECONDS:
                return known[2]
            if self._registry is None:
                registry = ProcessorRegistry()
                load_all_processors(registry, quiet=True)
                self._registry = registry
            found = self._registry.detect_all(path)
            self._detected[name] = (now, changed, found)
            return found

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
