#!/usr/bin/env python3
"""Keep Live Photo stills and videos together during deduplication.

A Live Photo is two files (a still and a short video). Deduplication decides on
each file separately, so without this step it could drop one half of a pair and
keep the other. Pairs are identified by ``live_photo_pair_keys`` in the catalog
metadata; a still and a video from the same export that share a key belong together.
"""

from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set, Tuple

from common.files.types import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS


class LivePhotoIndex:
    """Maps each Live Photo component to its partner(s) by source path."""

    def __init__(self) -> None:
        self._stills: Dict[Tuple[str, str, str], Set[str]] = defaultdict(set)
        self._videos: Dict[Tuple[str, str, str], Set[str]] = defaultdict(set)

    def add(self, entry: Dict[str, Any]) -> None:
        """Register a catalog entry. Entries without pair keys are ignored."""
        keys = (entry.get("metadata") or {}).get("live_photo_pair_keys")
        path = entry.get("source_path")
        if not keys or not path:
            return

        suffix = Path(path).suffix.lower()
        if suffix in IMAGE_EXTENSIONS:
            side = self._stills
        elif suffix in VIDEO_EXTENSIONS:
            side = self._videos
        else:
            return

        processor = entry.get("_processor", "")
        export = entry.get("_export_name", "")
        for key in keys:
            side[(processor, export, key)].add(path)

    def partners(self) -> Dict[str, Set[str]]:
        """Return partner paths for every file that is part of a complete pair."""
        result: Dict[str, Set[str]] = defaultdict(set)
        for key, stills in self._stills.items():
            for video in self._videos.get(key, ()):
                for still in stills:
                    result[still].add(video)
                    result[video].add(still)
        return dict(result)


def preferred_candidates(
    exact_groups: Dict[str, List[Dict[str, Any]]],
    partners: Dict[str, Set[str]],
) -> Dict[str, List[Dict[str, Any]]]:
    """Choose which members of each exact group may be the copy that is kept.

    Members of an exact group are byte-identical, so preferring one costs no
    quality. Stills that have a video win over those that don't, and videos then
    follow the still that was kept.

    Args:
        exact_groups: Files grouped by content hash.
        partners: Output of LivePhotoIndex.partners().

    Returns:
        Content hash -> preferred members, for groups containing Live Photo files.
    """
    preferred: Dict[str, List[Dict[str, Any]]] = {}
    dropped_stills: Set[str] = set()
    video_groups: Dict[str, List[Dict[str, Any]]] = {}

    for content_hash, files in exact_groups.items():
        paired = [f for f in files if f.get("source_path") in partners]
        if not paired:
            continue
        if Path(paired[0]["source_path"]).suffix.lower() in VIDEO_EXTENSIONS:
            video_groups[content_hash] = paired
            continue
        # Settle on one still so that the videos below can follow it
        preferred[content_hash] = paired[:1]
        dropped_stills.update(f["source_path"] for f in paired[1:])

    for content_hash, paired in video_groups.items():
        following = [f for f in paired if partners[f["source_path"]] - dropped_stills]
        preferred[content_hash] = following or paired

    return preferred


def find_split_pairs(
    dropped: Iterable[str], partners: Dict[str, Set[str]]
) -> Dict[str, str]:
    """Find dropped files whose Live Photo partner is being kept.

    Args:
        dropped: Source paths that deduplication would skip.
        partners: Output of LivePhotoIndex.partners().

    Returns:
        Source path to keep after all -> the partner that requires it.
    """
    remaining = {path for path in dropped if path in partners}
    rescued: Dict[str, str] = {}

    # Keeping one file can require another when several files share a pair key
    changed = True
    while changed:
        changed = False
        for path in sorted(remaining):
            kept = partners[path] - remaining
            if kept:
                rescued[path] = min(kept)
                remaining.discard(path)
                changed = True

    return rescued
