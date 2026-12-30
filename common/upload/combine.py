"""Give an asset what other copies know, also if its caption has contact names."""

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from common.upload.caption_store import CaptionStore, Saved
from common.upload.details import (
    Details,
    can_merge,
    correct_senders,
    find_improvements,
    get_description,
    merge_descriptions,
    missing_lines,
    pair_lines,
    replace_lines,
)


def improve(
    asset: Dict[str, Any],
    copies: Iterable[Details],
    store: Optional[CaptionStore],
    others: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    """Find out what to change in an asset, so that it has what the copies know.

    memoria captions replaces numbers with names. So the original captions are compared,
    or else the lines with the numbers would be added again. The store is updated for
    the change, so make it right after this.

    Args:
        asset: The asset, with its exifInfo.
        copies: Details of files with the same photo or video.
        store: The original captions, if memoria captions changed any.
        others: Assets in Immich with the same photo or video.

    Returns:
        What to change, in the form that Immich takes. Empty if there is nothing.
    """
    copies = list(copies)
    texts = [Details(get_description(other)) for other in others]
    changes = find_improvements(asset, [*copies, *texts])
    if store is None:
        return changes
    saved = store.get(asset["id"])
    saved_others = [store.get(other["id"]) for other in others]
    current = _description(asset)
    if not (saved or any(saved_others)) or not can_merge(current):
        return changes

    changes.pop("description", None)
    original = saved.original_of(current) if saved else current
    # Writing the names was interrupted, so this does it
    unfinished = saved and current == saved.previous
    shown = saved.written if saved and unfinished else current
    original, shown = correct_senders(original), correct_senders(shown)
    more: List[Tuple[str, str]] = [(c.description, c.description) for c in copies]
    for other, before in zip(others, saved_others):
        text = _description(other)
        more.append((before.original_of(text) if before else text, text))
    for text, text_shown in more:
        new = missing_lines(original, text)
        if new:
            original = merge_descriptions(original, [new])
            names = pair_lines(text, text_shown)
            shown = merge_descriptions(shown, [replace_lines(new, names)])
    if shown == current:
        return changes
    changes["description"] = shown
    if (saved or original != shown) and not (saved and saved.is_edited(current)):
        store.put(asset["id"], Saved(original, shown, current))
        links = {k: v for o in others for k, v in store.links(o["id"]).items()}
        store.add_links(asset["id"], {**links, **store.links(asset["id"])})
    return changes


def _description(asset: Dict[str, Any]) -> str:
    # As memoria captions compares them
    return get_description(asset).replace("\r\n", "\n").strip()
