"""Remember what became of each file of an export.

Processors copy files in many places. So instead of asking each of them, the shared
functions that copy, rename and set aside files report here what they did. After all
processors of an export are done, common.failures.accounting compares that with what is
in the export.

Nothing is remembered outside of recording(). There is one Outcomes per process, which
all threads share, as processors copy in threads.
"""

import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Set,
    Tuple,
    Union,
)

if TYPE_CHECKING:
    from common.failures.tracker import FailureTracker

AnyPath = Union[str, Path]

# What became of a file
PROCESSED = "processed"
SET_ASIDE = "set_aside"

SOURCE_MISSING = "source_missing"
COPY_FAILED = "copy_failed"


@dataclass(frozen=True)
class FailedCopy:
    """A file of the export that could not be written to the output.

    Attributes:
        source: The original.
        reason: SOURCE_MISSING or COPY_FAILED.
        error: What went wrong.
        other_copies: The same photo elsewhere, none of which could be used either.
    """

    source: str
    reason: str
    error: str
    other_copies: Tuple[str, ...] = ()

    @classmethod
    def from_error(cls, source: AnyPath, error: BaseException) -> "FailedCopy":
        """Describe an error of copy_original() or of anything else."""
        if isinstance(error, CopyError):
            return error.failed
        missing = not os.path.exists(source)
        return cls(str(source), SOURCE_MISSING if missing else COPY_FAILED, str(error))


class CopyError(OSError):
    """Neither a file nor any of its other copies could be copied."""

    def __init__(self, failed: FailedCopy):
        super().__init__(failed.error)
        self.failed = failed


class Outcomes:
    """What became of the files of one or more exports."""

    def __init__(self) -> None:
        # Files that were written -> the originals they are made from
        self.made: Dict[str, Set[str]] = {}
        # Originals that a report in issues/ is about
        self.reported: Set[str] = set()
        # Originals that were left out -> the same photo that was chosen instead
        self.duplicates: Dict[str, str] = {}
        self._copies: Dict[str, List[str]] = {}
        self._groups: Dict[int, Dict[str, Dict[str, Any]]] = {}
        self._trackers: List["FailureTracker"] = []
        self._folders: Dict[str, str] = {}
        self._lock = threading.RLock()

    def __getstate__(self) -> Dict[str, Any]:
        """Leave out what is only needed while processing, to return it to a parent."""
        return {
            "made": self.made,
            "reported": self.reported,
            "duplicates": self.duplicates,
        }

    def __setstate__(self, state: Dict[str, Any]) -> None:
        self.__init__()  # type: ignore[misc]
        self.__dict__.update(state)

    def add(self, other: "Outcomes") -> None:
        """Take over what another process or processor did."""
        for path, sources in other.made.items():
            self.made.setdefault(path, set()).update(sources)
        self.reported |= other.reported
        self.duplicates.update(other.duplicates)

    def key(self, path: AnyPath) -> str:
        """Return the same text for all ways to write a path, such as over a link."""
        folder, name = os.path.split(os.path.abspath(path))
        if folder not in self._folders:
            self._folders[folder] = os.path.realpath(folder)
        return os.path.join(self._folders[folder], name)

    # What is reported by the shared functions

    def copied(self, source: AnyPath, dest: AnyPath) -> None:
        with self._lock:
            self.made.setdefault(self.key(dest), set()).add(self.key(source))

    def moved(self, renamed: Mapping[str, str]) -> None:
        with self._lock:
            # All at once, as files can swap names
            found = {
                self.key(new): self.made.pop(self.key(old), set())
                for old, new in renamed.items()
            }
            for path, sources in found.items():
                self.made.setdefault(path, set()).update(sources)

    def report(self, source: AnyPath) -> None:
        with self._lock:
            self.reported.add(self.key(source))

    def identical(self, copies: Mapping[str, Iterable[str]]) -> None:
        """Note files with the same content: the chosen one, and all others."""
        with self._lock:
            for chosen, others in copies.items():
                known = self._copies.setdefault(self.key(chosen), [])
                for other in others:
                    if self.key(other) == self.key(chosen):
                        continue
                    self.duplicates[self.key(other)] = self.key(chosen)
                    if other not in known:
                        known.append(other)

    def group(
        self, manifest: Mapping[str, Any], content_hash: str
    ) -> Optional[Dict[str, Any]]:
        """Return the duplicates of a file across exports, or None if it has none."""
        with self._lock:
            groups = self._groups.get(id(manifest))
            if groups is None:
                groups = self._groups[id(manifest)] = {}
                for name, group in manifest.get("duplicates", {}).items():
                    if not name.startswith("perceptual_"):
                        groups[name] = group
                for group in manifest.get("duplicates", {}).values():
                    for entry in _entries(group):
                        groups.setdefault(entry.get("content_hash") or "", group)
            return groups.get(content_hash)

    def deduplicated(
        self, manifest: Mapping[str, Any], content_hash: str, source: str, skipped: bool
    ) -> None:
        """Note whether a file with copies in other places is left out."""
        group = self.group(manifest, content_hash)
        if group is None:
            return
        paths = [e["source_path"] for e in _entries(group) if e.get("source_path")]
        with self._lock:
            if skipped:
                if paths and self.key(paths[0]) != self.key(source):
                    self.duplicates[self.key(source)] = self.key(paths[0])
                return
            known = self._copies.setdefault(self.key(source), [])
            for path in paths:
                if self.key(path) != self.key(source) and path not in known:
                    known.append(path)

    def other_copies(self, source: AnyPath) -> List[str]:
        with self._lock:
            return list(self._copies.get(self.key(source), []))

    # What the reports of a crashed processor need

    def add_tracker(self, tracker: "FailureTracker") -> None:
        with self._lock:
            self._trackers.append(tracker)

    def take_open_trackers(self) -> List["FailureTracker"]:
        """Return the trackers whose report wasn't written, and forget all of them."""
        with self._lock:
            trackers, self._trackers = self._trackers, []
        return [tracker for tracker in trackers if not tracker.is_handled]

    # What became of them

    def results(self) -> Dict[str, str]:
        """Return PROCESSED or SET_ASIDE for each original that has an outcome.

        Only files that exist count, whatever was planned.
        """
        found: Dict[str, str] = {}
        for path, sources in self.made.items():
            if not os.path.isfile(path):
                continue
            outcome = SET_ASIDE if "issues" in Path(path).parts[:-1] else PROCESSED
            for source in sources:
                if found.get(source) != PROCESSED:
                    found[source] = outcome
        for source in self.reported:
            found.setdefault(source, SET_ASIDE)
        for source in self.duplicates:
            seen = {source}
            chosen = self.duplicates[source]
            while chosen not in found and chosen in self.duplicates:
                if chosen in seen:
                    break
                seen.add(chosen)
                chosen = self.duplicates[chosen]
            if source not in found and chosen in found:
                found[source] = found[chosen]
        return found


def _entries(group: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Return all files of a group of duplicates. The one that is kept comes first."""
    return [
        entry
        for entry in (
            group.get("best_quality"),
            group.get("primary"),
            *group.get("secondary", []),
        )
        if entry
    ]


_current: Optional[Outcomes] = None


def current() -> Optional[Outcomes]:
    """Return where to report what happens to files, or None if nobody asks."""
    return _current


@contextmanager
def recording(outcomes: Optional[Outcomes] = None) -> Iterator[Outcomes]:
    """Remember what happens to files until the end of the block.

    A block within another one uses the same Outcomes, unless it brings its own.
    """
    global _current
    before = _current
    _current = outcomes or before or Outcomes()
    try:
        yield _current
    finally:
        _current = before


def note_copied(source: AnyPath, dest: AnyPath) -> None:
    """Report that a file was written from an original."""
    if _current:
        _current.copied(source, dest)


def note_moved(renamed: Mapping[str, str]) -> None:
    """Report that files of the output were renamed or moved. Takes old and new paths."""
    if _current and renamed:
        _current.moved(renamed)


def note_reported(source: AnyPath) -> None:
    """Report that a failure report has an entry about an original."""
    if _current:
        _current.report(source)


def copy_original(source: AnyPath, dest: AnyPath) -> None:
    """Copy a file of the export to the output.

    If that fails, its other copies are tried: those in the same export, and those that
    are skipped as duplicates in other exports.

    Raises:
        CopyError: If none of them can be copied
    """
    from common.files.utils import copy_file

    others = _current.other_copies(source) if _current else []
    first: Optional[FailedCopy] = None
    for path in (str(source), *others):
        try:
            copy_file(path, dest)
        except Exception as e:  # noqa: BLE001
            first = first or FailedCopy.from_error(path, e)
            continue
        if first:
            # The original counts as processed too, as its photo is there
            note_copied(source, dest)
        return
    assert first is not None
    raise CopyError(FailedCopy(first.source, first.reason, first.error, tuple(others)))
