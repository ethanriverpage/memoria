"""Recognize the same picture in files that were saved differently.

Services save photos again without changing them, for example as a progressive JPEG
instead of a baseline one. The media data is then different, but every pixel is the
same. The picture hash here covers the decoded pixels at full size. Pictures that merely
look alike have different hashes.
"""

import hashlib
import logging
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Optional

from common.output.progress import futures_progress
from common.upload.media_hash import PHASE_UPLOAD, Media, combine, describe_jpeg
from common.upload.memory import UploadMemory

logger = logging.getLogger(__name__)

_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
# Each decoded picture needs a lot of memory
_MAX_THREADS = 8


def find_pictures(
    memory: UploadMemory, media: Dict[Path, Media], threads: int, store: bool = True
) -> Dict[str, str]:
    """Find the picture hash that belongs to each media hash.

    Files with the same media hash have the same picture, so each has to be decoded only
    once, and never again if the result can be stored.

    Args:
        memory: Holds the picture hashes that are known already.
        media: The files.
        threads: Number of pictures to decode at once.
        store: Whether to store new results. Needs a memory that can be changed.

    Returns:
        Picture hashes by media hash. Those of files without one are missing.
    """
    found = memory.find_pictures(m.hash for m in media.values() if m.hash)
    paths: Dict[str, Path] = {}
    # The halves of a Live Photo belong together, so its photo is not replaced by a
    # plain one
    live = {m.hash for m in media.values() if m.content_id}
    for path, item in media.items():
        if (
            item.hash
            and item.hash not in found
            and item.hash not in live
            and path.suffix.lower() in _EXTENSIONS
        ):
            paths.setdefault(item.hash, path)
    if not paths:
        return found

    new: Dict[str, str] = {}
    with ThreadPoolExecutor(max(1, min(threads, _MAX_THREADS))) as executor:
        futures = {executor.submit(hash_picture, p): h for h, p in paths.items()}
        try:
            for future in futures_progress(
                futures, PHASE_UPLOAD, "Comparing pictures", batched=False
            ):
                picture = future.result()
                if picture:
                    new[futures[future]] = picture
                if store and len(new) >= 500:
                    memory.remember_pictures(new)
                    found.update(new)
                    new = {}
        except BaseException:  # Ctrl+C: don't work through the rest first
            for future in futures:
                future.cancel()
            raise
        finally:
            if store:
                memory.remember_pictures(new)
    found.update(new)
    return found


def hash_picture(path: Path) -> Optional[str]:
    """Hash what a photo shows. A rotation that is only noted in the file is ignored.

    Returns:
        The hash, or None for animations, damaged files and what can't be decoded
        exactly.
    """
    from PIL import Image

    try:
        with path.open("rb") as f:
            start = f.read(26)
        # Pillow reduces these to 8 bits, so different pictures could become the same
        if start.startswith(b"\x89PNG") and start[24] == 16:
            return None
        # The video of a motion photo, or a second picture with more light
        end = None
        if start.startswith(b"\xff\xd8"):
            end = describe_jpeg(path)["end"]
            if end is None:
                return None
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            Image.init()  # Otherwise Pillow may not know WebP yet
            # JPEGs with a second picture are opened as MPO
            with Image.open(path, formats=("JPEG", "PNG", "WEBP")) as image:
                if image.format != "MPO" and getattr(image, "n_frames", 1) > 1:
                    return None
                image.load()
                pixels = _in_common_mode(image)
        digest = hashlib.sha256(pixels.tobytes()).hexdigest()
        return combine("picture", pixels.mode, pixels.size, digest, end)
    except Exception as e:  # Decoders fail in many ways on damaged files
        logger.debug("Could not decode %s: %s", path, e)
        return None


def _in_common_mode(image):
    """Convert pictures that hold the same colors in another way. Loses nothing."""
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        image = image.convert("RGBA")
        return image.convert("RGB") if image.getextrema()[3][0] == 255 else image
    return image.convert("RGB") if image.mode in ("1", "L", "P") else image
