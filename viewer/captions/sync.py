"""Bring the captions in Immich in line with the viewer's contacts.

Every caption is made again from the original one. So it doesn't matter which names
were written before: renaming, merging and separating contacts all work.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Set

from common.upload.caption_store import CaptionStore, Links, Saved
from common.upload.immich_api import ImmichAPIClient, ImmichAPIError
from viewer.captions.people import Ambiguous, Directory, NotFound
from viewer.captions.text import (
    PLATFORMS,
    Person,
    is_from_memoria,
    normalize,
    rename_people,
)

# Something is wrong with Immich, not with one photo
_MAX_FAILURES_IN_A_ROW = 5


class Change(NamedTuple):
    asset_id: str
    before: str
    after: str


@dataclass
class Result:
    """What was found and done. The lists and sets are private."""

    captions: int = 0
    edited: int = 0  # Changed by someone else since, so left alone
    failed: int = 0
    gone: int = 0  # Not in Immich anymore
    done: int = 0
    changes: List[Change] = field(default_factory=list)
    unclear: Set[str] = field(default_factory=set)
    unknown: Set[str] = field(default_factory=set)


def sync(
    immich: ImmichAPIClient,
    user_id: str,
    store: CaptionStore,
    directory: Directory,
    by_name: bool = False,
    apply: bool = False,
) -> Result:
    """Write the names of contacts into captions.

    Args:
        immich: Where the captions are.
        user_id: Account of the key. Photos of others in shared albums are left alone.
        store: Keeps the original captions.
        directory: The contacts.
        by_name: Also match people by name, if only one contact has it.
        apply: Change Immich. Otherwise only report what would change.

    Raises:
        ImmichAPIError: If Immich can't be read, or keeps refusing changes
    """
    result = Result()
    failures = 0
    for asset in _assets(immich, user_id):
        current = normalize((asset.get("exifInfo") or {}).get("description"))
        saved = store.get(asset["id"])
        if saved is None and not is_from_memoria(current):
            continue
        result.captions += 1
        if saved and saved.is_edited(current):
            result.edited += 1
            continue

        # An upload may have added messages from another copy since
        original = saved.original_of(current) if saved else current
        new_links: Links = {}
        known = store.links(asset["id"])
        after = normalize(
            rename_people(
                original,
                lambda p: _name(p, directory, by_name, known, new_links, result),
            )
        )
        if apply and new_links:
            store.add_links(asset["id"], new_links)
        if after == current:
            continue
        result.changes.append(Change(asset["id"], current, after))
        if not apply:
            continue
        # First, so that the original can't be lost
        store.put(asset["id"], Saved(original, after, current))
        try:
            immich.set_description(asset["id"], after)
        except ImmichAPIError:
            result.failed += 1
            failures += 1
            if failures >= _MAX_FAILURES_IN_A_ROW:
                raise
            continue
        failures = 0
        result.done += 1
    return result


def undo(immich: ImmichAPIClient, store: CaptionStore, apply: bool = False) -> Result:
    """Put the original captions back, except where someone changed them since.

    Raises:
        ImmichAPIError: If Immich can't be reached
    """
    result = Result()
    failures = 0
    for asset_id, saved in store.all():
        result.captions += 1
        try:
            asset = immich.get_asset(asset_id)
            current = normalize((asset.get("exifInfo") or {}).get("description"))
            if saved.is_edited(current):
                result.edited += 1
                continue
            original = saved.original_of(current)
            if current != original:
                result.changes.append(Change(asset_id, current, original))
                if apply:
                    immich.set_description(asset_id, original)
                    result.done += 1
            if apply:
                store.forget(asset_id)
            failures = 0
        except ImmichAPIError as e:
            if e.status_code in (400, 404):  # The photo was deleted
                result.gone += 1
                continue
            result.failed += 1
            failures += 1
            if failures >= _MAX_FAILURES_IN_A_ROW:
                raise
    return result


def _name(
    person: Person,
    directory: Directory,
    by_name: bool,
    known: Links,
    new_links: Links,
    result: Result,
) -> Optional[str]:
    key = (f"{person.platform}/{person.service}", person.text)
    match = directory.follow(known[key]) if key in known else None
    if match is None:
        try:
            match = directory.find(person, by_name)
        except Ambiguous:
            result.unclear.add(person.text)
            return None
        except NotFound:
            result.unknown.add(person.text)
            return None
        if match and match.link:
            new_links[key] = match.link
    return match.name if match else None


def _assets(immich: ImmichAPIClient, user_id: str) -> Iterator[Dict[str, Any]]:
    """Return the photos and videos in memoria's albums, each of them once."""
    seen: Set[str] = set()
    for album in immich.list_albums():
        if album["albumName"].split("/")[0] not in PLATFORMS:
            continue
        for asset in immich.list_assets_with_details(album["id"]):
            if asset["id"] in seen or asset.get("ownerId", user_id) != user_id:
                continue
            seen.add(asset["id"])
            yield asset
