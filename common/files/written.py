"""Know which files in an output folder came from which source.

Runs can share an output folder. A name that is taken may only be used again for the
same source; anything else would replace another photo. The output itself doesn't tell,
as details, overlays and file extensions are changed after copying. So each folder has
a small record of names and the hashes of their sources.

Files without an entry, such as those of older versions, are compared by their media
data. If that isn't possible they count as different: a copy is better than a loss.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple, Union

logger = logging.getLogger(__name__)

# Starts with a dot, so that scans and uploads leave it out
RECORD_NAME = ".memoria-sources.jsonl"

_NUMBER = re.compile(r"_(\d+)$")


class Source(NamedTuple):
    """What an output file is made of.

    Attributes:
        path: The original file.
        content_hash: Its xxHash64, if it is known already.
        overlay: A picture that is put on top.
    """

    path: Union[str, Path]
    content_hash: Optional[str] = None
    overlay: Union[str, Path, None] = None


class WrittenFiles:
    """The files of an output folder, as they were before this run."""

    def __init__(self, folder: Union[str, Path], compare: Iterable[Any] = ()):
        """Look at a folder.

        Args:
            folder: Output folder. It doesn't have to exist yet.
            compare: Paths of all originals in this run. They are read together, and
                only if there are files without an entry, as reading them one by one
                takes long.
        """
        self.folder = Path(folder)
        self._compare = compare
        self._keys: Dict[Tuple[str, Optional[str]], Optional[str]] = {}
        self._media: Optional[Dict[Path, Optional[str]]] = None
        self._new: Dict[str, str] = {}
        self._record = read_record(self.folder)
        # Names are compared in lowercase, as some file systems do
        self._names: Dict[str, str] = {}
        self._groups: Dict[str, List[str]] = {}
        if self.folder.is_dir():
            for path in self.folder.iterdir():
                if not path.name.startswith(".") and path.is_file():
                    self._names[path.name.lower()] = path.name
                    base = _NUMBER.sub("", path.stem.lower())
                    self._groups.setdefault(base, []).append(path.name)
        # Names that were given at first, before the extension was corrected. The file
        # can have got another number then
        self._former: Dict[str, List[str]] = {}
        for name in self._record:
            if name.lower() not in self._names:
                base = _NUMBER.sub("", Path(name).stem.lower())
                self._former.setdefault(base, []).append(name)

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._names

    def stems_of(self, base: str, source: Source) -> List[str]:
        """Return the names, without extension, that a source was written to.

        Names that files had before their extension was corrected come last.

        Args:
            base: Name without number and extension. Only its variants are returned.
            source: The source to look for.
        """
        names = self._groups.get(base.lower(), [])
        former = self._former.get(base.lower(), [])
        key = self._key(source) if former else None
        found = []
        for stems in (
            {Path(name).stem for name in names if self.is_from(name, source)},
            {Path(name).stem for name in former if key and self._record[name] == key},
        ):
            found += sorted(stems, key=lambda stem: (len(stem), stem))
        return list(dict.fromkeys(found))

    def was_used(self, name: str) -> bool:
        """Return whether a file had this name before its extension was corrected."""
        return name in self._record

    def recorded_names(self, source: Source) -> List[str]:
        """Return the files that were made from a source, as far as is recorded."""
        key = self._key(source)
        return sorted(
            name for name in self._names.values() if key and self._record.get(name) == key
        )

    def is_from(self, name: str, source: Source) -> bool:
        """Return whether a file in the folder was made from a source."""
        actual = self._names.get(name.lower())
        if actual is None:
            return False
        recorded = self._record.get(actual)
        if recorded is not None:
            return recorded == self._key(source)
        if source.overlay:
            return False  # Its media data was changed
        if source.content_hash and _NUMBER.sub("", Path(actual).stem).endswith(
            f"-{source.content_hash[:8]}"
        ):
            return True  # The name says so
        media = self._read_media(source)
        media_hash = media.get(Path(source.path))
        return media_hash is not None and media_hash == media.get(self.folder / actual)

    def will_write(self, name: str, source: Source) -> None:
        """Note what a file is going to be made from."""
        key = self._key(source)
        if key is None:
            # An old entry would be wrong now
            key = ""
        self._new[name] = key

    def save(self) -> None:
        """Add what is new to the record. Call it before writing the files."""
        _append(
            self.folder,
            {n: key for n, key in self._new.items() if self._record.get(n) != key},
        )
        self._record.update(self._new)
        self._new = {}

    def _key(self, source: Source) -> Optional[str]:
        """Identify a source by its content. None if it can't be read."""
        from common.dedup.hashing import compute_content_hash

        cached = (str(source.path), str(source.overlay) if source.overlay else None)
        if cached not in self._keys:
            try:
                key = source.content_hash or compute_content_hash(source.path)
                if source.overlay:
                    key += f"+{compute_content_hash(source.overlay)}"
                self._keys[cached] = key
            except OSError:
                self._keys[cached] = None
        return self._keys[cached]

    def _read_media(self, source: Source) -> Dict[Path, Optional[str]]:
        if self._media is None:
            old = [
                self.folder / name
                for name in self._names.values()
                if name not in self._record
            ]
            logger.info(
                "Comparing with %d file(s) in %s that have no entry...",
                len(old),
                self.folder.name,
            )
            self._media = _media_hashes([*old, *map(Path, self._compare)])
        path = Path(source.path)
        if path not in self._media:
            self._media.update(_media_hashes([path]))
        return self._media


def same_source(
    first: Path, second: Path, record: Optional[Mapping[str, str]] = None
) -> bool:
    """Return whether two files in one output folder were made from the same source.

    Args:
        first: A file.
        second: Another one.
        record: The record of their folder, if it was read already.
    """
    if record is None:
        record = read_record(first.parent)
    if first.name in record and second.name in record:
        return bool(record[first.name]) and record[first.name] == record[second.name]
    media = _media_hashes([first, second])
    return media[first] is not None and media[first] == media[second]


def note_renamed(renamed: Mapping[str, str]) -> None:
    """Update the records after files were renamed within their folders.

    Args:
        renamed: Old and new paths.
    """
    folders: Dict[Path, Dict[str, str]] = {}
    for old, new in renamed.items():
        folders.setdefault(Path(old).parent, {})[Path(old).name] = Path(new).name
    for folder, names in folders.items():
        record = read_record(folder)
        _append(folder, {new: record[old] for old, new in names.items() if old in record})


def listed_sources(metadata: Any) -> List[str]:
    """Return the paths of all originals that metadata.json lists."""
    found: Dict[str, None] = {}
    waiting = [metadata]
    while waiting:
        item = waiting.pop()
        if isinstance(item, list):
            waiting.extend(item)
        elif isinstance(item, dict):
            for key, value in item.items():
                if key == "source_path" and isinstance(value, str):
                    found[value] = None
                elif key == "source_paths" and isinstance(value, dict):
                    found.update(dict.fromkeys(filter(None, value.values())))
                else:
                    waiting.append(value)
    return list(found)


def _media_hashes(paths: List[Path]) -> Dict[Path, Optional[str]]:
    from common.upload.media_hash import read_media

    found = read_media([p for p in paths if p.is_file()], show_progress=False)
    return {path: found[path].hash if path in found else None for path in paths}


def read_record(folder: Path) -> Dict[str, str]:
    """Read which source each file came from. Later lines replace earlier ones."""
    try:
        text = (folder / RECORD_NAME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    record = {}
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # Cut off when a run was stopped
        if isinstance(entry, dict):
            name, source = entry.get("name"), entry.get("source")
            if isinstance(name, str) and isinstance(source, str):
                record[name] = source
    return record


def _append(folder: Path, entries: Mapping[str, str]) -> None:
    if not entries:
        return
    lines = [json.dumps({"name": n, "source": s}) for n, s in entries.items()]
    folder.mkdir(parents=True, exist_ok=True)
    # Only adds lines, as another process can write to the same folder. The empty line
    # at the start ends one that was cut off
    with (folder / RECORD_NAME).open("ab", buffering=0) as f:
        f.write(("\n" + "\n".join(lines) + "\n").encode())
