"""Let the user say which overlay belongs to which video of a Snapchat message."""

import hashlib
import io
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from common.media.overlay import find_visible_part, open_overlay_image
from processors.snapchat_messages.matching import (
    MatchError,
    OverlayCase,
    apply_matches,
    find_cases,
)
from viewer.runs.errors import RunError

logger = logging.getLogger(__name__)


class OverlayMatcher:
    """Works on the cases in the output of runs, one at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()  # Adding overlays needs all processors
        self._busy_lock = threading.Lock()
        # Output and ID of the cases that are being saved
        self._busy: Set[Tuple[Path, str]] = set()
        # Looking through a large output for every picture would take long
        self._known: Dict[Tuple[Path, str], OverlayCase] = {}

    def is_busy(self, output: Optional[Path] = None) -> bool:
        """Whether files in an output, or in any, are being changed."""
        with self._busy_lock:
            return any(output in (None, busy) for busy, _ in self._busy)

    def list(self, output: Path) -> List[Dict[str, Any]]:
        """Return the cases of an output, without those that are being saved."""
        with self._busy_lock:
            busy = set(self._busy)
        return [
            {
                "id": id,
                "created": case.messages[0].get("created"),
                "messages": [
                    {
                        "sender": message.get("sender"),
                        "is_sender": bool(message.get("is_sender")),
                        "is_group": message.get("conversation_type") == "group",
                        "conversation": message.get(
                            # The ID of a group means nothing to anyone
                            "conversation_title"
                            if message.get("conversation_type") == "group"
                            else "conversation_id"
                        ),
                        "content": message.get("content") or "",
                    }
                    for message in case.messages
                ],
                "videos": len(case.videos),
                "overlays": len(case.overlays),
            }
            for id, case in self._cases(output).items()
            if (output, id) not in busy
        ]

    def video(self, output: Path, id: str, number: int) -> Path:
        """Return the path of a video of a case."""
        return self._pick(self._find(output, id).videos, number)

    def overlay(
        self, output: Path, id: str, number: int, cropped: bool = False
    ) -> bytes:
        """Return an overlay of a case as a PNG, whatever its own format is.

        Args:
            output: Output folder of the run.
            id: The case.
            number: Position of the overlay.
            cropped: Leave out the transparent part around it.
        """
        path = self._pick(self._find(output, id).overlays, number)
        try:
            buffer = io.BytesIO()
            with open_overlay_image(path) as image:
                box = find_visible_part(image) if cropped else None
                image.convert("RGBA").crop(box).save(buffer, "PNG")
        except Exception:
            raise RunError(
                404, "OVERLAY_DAMAGED", "This overlay can't be shown."
            ) from None
        return buffer.getvalue()

    def begin(self, output: Path, id: str) -> None:
        """Reserve a case. save() must follow, which ends that."""
        with self._busy_lock:
            if (output, id) in self._busy:
                raise RunError(409, "ALREADY_SAVING", "This is already being saved.")
            self._busy.add((output, id))

    def save(
        self, output: Path, id: str, chosen: Sequence[Optional[int]]
    ) -> List[Path]:
        """Add the chosen overlays to the videos of a case, after begin().

        It takes a few seconds for each video.

        Args:
            output: Output folder of the run.
            id: The case.
            chosen: For each video, the number of its overlay, or None.

        Returns:
            The new videos.
        """
        try:
            with self._lock:
                case = self._find(output, id)
                numbers = [number for number in chosen if number is not None]
                if (
                    len(chosen) != len(case.videos)
                    or not all(0 <= n < len(case.overlays) for n in numbers)
                ):
                    raise RunError(
                        422, "BAD_MATCHES", "These overlays don't fit the videos."
                    )
                return apply_matches(case, chosen)
        except (MatchError, OSError) as error:
            logger.warning("An overlay couldn't be added: %s", error)
            raise RunError(
                500,
                "NOT_SAVED",
                "The overlay couldn't be added. Check the free disk space, or choose "
                "None.",
            ) from error
        finally:
            with self._busy_lock:
                self._busy.remove((output, id))
                self._known.pop((output, id), None)

    def _cases(self, output: Path) -> Dict[str, OverlayCase]:
        # Named after their folder, which stays the same while others are done
        cases = {
            hashlib.sha256(
                str(case.folders[0].relative_to(output)).encode()
            ).hexdigest()[:16]: case
            for case in find_cases(output)
        }
        self._known.update({(output, id): case for id, case in cases.items()})
        return cases

    def _find(self, output: Path, id: str) -> OverlayCase:
        case = self._known.get((output, id))
        if case is None or not case.folders[0].is_dir():
            case = self._cases(output).get(id)
        if case is None:
            raise RunError(404, "CASE_NOT_FOUND", "This was already saved.")
        return case

    @staticmethod
    def _pick(paths: Sequence[Path], number: int) -> Path:
        if number >= len(paths):
            raise RunError(404, "FILE_NOT_FOUND", "There is no such file.")
        return paths[number]
