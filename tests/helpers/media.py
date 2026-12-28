"""Make small media files, and copies of them with other details."""

import random
import shutil
import subprocess
from pathlib import Path

from PIL import Image

# An iPhone's notes in a photo, with only the content ID (tag 0x11)
_APPLE = b"Apple iOS\0\0\1MM\0\1\0\x11\0\2" + bytes([0, 0, 0, 37, 0, 0, 0, 32]) + bytes(4)


def picture(path: Path, seed: int, size=(48, 32), content_id: str = "", **options) -> Path:
    """Write a picture. The same seed gives the same pixels."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pixels = random.Random(seed).randbytes(size[0] * size[1] * 3)
    image = Image.frombytes("RGB", size, pixels)
    if content_id:
        exif = Image.Exif()
        exif.get_ifd(0x8769)[0x927C] = _APPLE + content_id.encode() + b"\0"
        options["exif"] = exif
    image.save(path, **options)
    return path


def animation(path: Path, *seeds: int, duration: int = 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = [
        Image.frombytes("L", (16, 16), random.Random(s).randbytes(256)) for s in seeds
    ]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration)
    return path


def video(path: Path, seed: int, content_id: str = "", size: str = "64x48") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    source = f"color=c=0x{seed * 40503 % 0xFFFFFF:06x}:s={size}:d=0.4:r=5"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source]
    subprocess.run([*command, "-pix_fmt", "yuv420p", str(path)], check=True)
    if content_id:
        write_tags(path, f"-Keys:ContentIdentifier={content_id}")
    return path


def write_tags(path: Path, *tags: str) -> None:
    command = ["exiftool", "-q", "-q", "-overwrite_original", *tags, str(path)]
    subprocess.run(command, check=True)


def copy_with_details(source: Path, target: Path, text: str = "other") -> Path:
    """Copy a file as another backup would have it: same media, other bytes."""
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    write_tags(
        target, "-CreateDate=2024:01:02 03:04:05", f"-Description={text}", f"-Comment={text}"
    )
    assert target.read_bytes() != source.read_bytes()
    return target
