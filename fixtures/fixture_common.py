"""
Shared pieces for the synthetic export generators: one fictional owner, their
fictional contacts, and real (decodable) media files.

Everything is invented. Phone numbers use the 555-0100..0199 range and emails
use example.com, both of which are reserved for fiction and documentation.

Needs Pillow and ffmpeg. HEIC files also need pillow-heif, or macOS (sips).
"""

import io
import json
import os
import random
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw

UTC = timezone.utc

# How much of everything to make. "conversations" applies to each platform.
SIZES = {
    "small": {"conversations": 4, "messages": 12, "albums": 3, "camera_roll": 16},
    "medium": {"conversations": 8, "messages": 40, "albums": 6, "camera_roll": 50},
    "large": {"conversations": 20, "messages": 120, "albums": 12, "camera_roll": 160},
}


@dataclass(frozen=True)
class Person:
    name: str
    handle: str
    phone: str

    @property
    def email(self) -> str:
        return f"{self.handle}@example.com"

    @property
    def first(self) -> str:
        return self.name.split()[0]


OWNER = Person("Alex Rivera", "alexrivera", "+14045550100")

_FRIEND_NAMES = [
    "Jordan Blake", "Sam Whitfield", "Casey Nguyen", "Morgan Ellis",
    "Taylor Brooks", "Riley Okafor", "Jamie Santos", "Drew Callahan",
    "Quinn Harper", "Avery Lindqvist", "Reese Moreau", "Skyler Patel",
    "Rowan Fischer", "Emerson Cole", "Finley Adeyemi", "Harper Novak",
    "Dakota Reyes", "Parker Ishii", "Hayden Marsh", "Kendall Voss",
]  # fmt: skip
_AREA_CODES = ["404", "212", "310", "617"]
FRIENDS = [
    Person(
        name,
        name.lower().replace(" ", "_"),
        f"+1{_AREA_CODES[i % 4]}55501{i + 1:02d}",
    )
    for i, name in enumerate(_FRIEND_NAMES)
]

TEXTS = [
    "Hey, are we still on for lunch tomorrow?",
    "I'll be there in 10 minutes",
    "Thanks for helping me move yesterday",
    "What time does the movie start?",
    "I'm running late, sorry!",
    "Did you see the game last night?",
    "Happy birthday! 🎉",
    "Sounds good to me",
    "lol no way 😂",
    "Can you send me the address?",
    "https://example.com/article-worth-reading",
    "That's a good point, I hadn't thought of it that way. Let me check with "
    "everyone else and I'll get back to you by the end of the week.",
]
CAPTIONS = [
    "Check this out!",
    "From this weekend",
    "Look who I ran into",
    "",
    "Best view in town 🌄",
    "",
]

# Public landmarks only
PLACES = [
    ("Yellowstone National Park", 44.4280, -110.5885),
    ("Grand Canyon National Park", 36.1069, -112.1129),
    ("Central Park", 40.7829, -73.9654),
    ("Golden Gate Park", 37.7694, -122.4862),
    ("Millennium Park", 41.8826, -87.6226),
]


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def write_json(path: Path, data, indent: Optional[int] = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=indent, ensure_ascii=False), "utf-8")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")


def write_bytes(path: Path, data: bytes, when: Optional[datetime] = None) -> None:
    """Write a file, optionally with the modification time a real export has."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if when:
        os.utime(path, (when.timestamp(), when.timestamp()))


def make_uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4)).upper()


def timeline(
    rng: random.Random, count: int, start_year: int = 2021, end_year: int = 2024
) -> List[datetime]:
    """`count` distinct moments, oldest first, whole seconds, in UTC."""
    start = datetime(start_year, 1, 1, tzinfo=UTC)
    seconds = int((datetime(end_year + 1, 1, 1, tzinfo=UTC) - start).total_seconds())
    return [
        start + timedelta(seconds=s) for s in sorted(rng.sample(range(seconds), count))
    ]


def clock12(dt: datetime, seconds: bool = True) -> str:
    """12-hour time without a leading zero, e.g. '4:20:19 AM'."""
    return f"{dt.hour % 12 or 12}:{dt:%M:%S %p}" if seconds else f"{dt.hour % 12 or 12}:{dt:%M %p}"


def fresh_dir(path: Path) -> Path:
    """Create an export folder. Never mixes into or deletes an existing one."""
    if path.exists() and any(path.iterdir()):
        raise SystemExit(f"{path} already exists. Remove it or choose another folder.")
    path.mkdir(parents=True, exist_ok=True)
    return path


# --------------------------------------------------------------------------
# Media
# --------------------------------------------------------------------------


def _picture(seed: str, size: Tuple[int, int]) -> Image.Image:
    """A colourful abstract picture. Different seeds look clearly different."""
    rng = random.Random(f"picture:{seed}")
    colour = lambda: tuple(rng.randrange(256) for _ in range(3))  # noqa: E731
    w, h = size
    img = Image.new("RGB", (4, 4))
    img.putdata([colour() for _ in range(16)])
    img = img.resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(img)
    for _ in range(9):
        x, y = rng.randrange(w), rng.randrange(h)
        rx, ry = rng.randrange(w // 12, w // 3), rng.randrange(h // 12, h // 3)
        shape = rng.choice([draw.ellipse, draw.rectangle])
        shape((x - rx, y - ry, x + rx, y + ry), fill=colour())
    return img


def _camera_exif(when: datetime, place, name: str = "") -> Image.Exif:
    exif = Image.Exif()
    stamp = when.strftime("%Y:%m:%d %H:%M:%S")
    exif[0x010F], exif[0x0110], exif[0x0132] = "Apple", "iPhone 13 Pro", stamp
    sub = exif.get_ifd(0x8769)
    sub[0x9003] = sub[0x9004] = stamp
    sub[0x9010] = sub[0x9011] = "+00:00"
    if place:
        dms = lambda v: (int(v), int(v * 60 % 60), round(v * 3600 % 60, 2))  # noqa: E731
        gps = exif.get_ifd(0x8825)
        gps[1], gps[2] = "N" if place[1] >= 0 else "S", dms(abs(place[1]))
        gps[3], gps[4] = "E" if place[2] >= 0 else "W", dms(abs(place[2]))
    return exif


def _encode_heic(img: Image.Image, exif: Optional[Image.Exif]) -> bytes:
    options = {"exif": exif} if exif else {}
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        buf = io.BytesIO()
        img.save(buf, "HEIF", quality=60, **options)
        return buf.getvalue()
    except ImportError:
        pass
    if not shutil.which("sips"):
        raise SystemExit("HEIC files need pillow-heif: pip install pillow-heif")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp, "in.jpg"), Path(tmp, "out.heic")
        img.save(src, "JPEG", quality=95, **options)
        subprocess.run(
            ["sips", "-s", "format", "heic", str(src), "--out", str(dst)],
            check=True,
            capture_output=True,
        )
        return dst.read_bytes()


def image_bytes(
    seed: str,
    fmt: str = "JPEG",
    size: Tuple[int, int] = (640, 480),
    camera: Optional[Tuple[datetime, Optional[tuple]]] = None,
) -> bytes:
    """An image file. `camera=(when, place)` adds the EXIF a phone writes;
    leave it out for platforms that strip metadata."""
    img = _picture(seed, size)
    exif = _camera_exif(*camera) if camera else None
    if fmt == "HEIC":
        return _encode_heic(img, exif)
    buf = io.BytesIO()
    options = {"exif": exif} if exif else {}
    if fmt in ("JPEG", "WEBP"):
        options["quality"] = 85
    img.save(buf, fmt, **options)
    return buf.getvalue()


def overlay_bytes(seed: str, fmt: str = "PNG", size=(360, 640)) -> bytes:
    """A mostly transparent caption bar, like a Snapchat overlay."""
    rng = random.Random(f"overlay:{seed}")
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    y = rng.randrange(size[1] // 5, size[1] * 4 // 5)
    draw.rectangle((0, y, size[0], y + 40), fill=(0, 0, 0, 150))
    draw.text((20, y + 14), f"overlay {seed}", fill=(255, 255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def _ffmpeg(args: List[str], suffix: str) -> bytes:
    if not shutil.which("ffmpeg"):
        raise SystemExit("Video and audio files need ffmpeg on the PATH.")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp, f"out{suffix}")
        subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", *args, "-threads", "1", str(out)],
            check=True,
        )
        return out.read_bytes()


def video_bytes(
    seed: str,
    suffix: str = ".mp4",
    size: Tuple[int, int] = (320, 240),
    when: Optional[datetime] = None,
) -> bytes:
    """A one-second H.264/AAC clip that pans across the seed's picture."""
    w, h = size
    with tempfile.TemporaryDirectory() as tmp:
        still = Path(tmp, "still.png")
        _picture(seed, (w + 40, h)).save(still)
        args = ["-loop", "1", "-framerate", "10", "-i", str(still)]
        args += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=22050"]
        args += ["-vf", f"crop={w}:{h}:n*4:0", "-t", "1"]
        args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
        args += ["-c:a", "aac", "-b:a", "32k"]
        if when:
            args += ["-metadata", f"creation_time={when:%Y-%m-%dT%H:%M:%SZ}"]
        return _ffmpeg(args, suffix)


def audio_bytes(seed: str, suffix: str = ".mp3") -> bytes:
    tone = random.Random(f"audio:{seed}").randrange(200, 900)
    source = f"sine=frequency={tone}:sample_rate=22050"
    return _ffmpeg(["-f", "lavfi", "-i", source, "-t", "1"], suffix)


# --------------------------------------------------------------------------
# Camera roll
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Shot:
    """One thing the owner took with their phone."""

    name: str  # IMG_0001.HEIC
    when: datetime
    place: Optional[tuple]
    data: bytes
    live_video: Optional[bytes] = None  # the moving half of a Live Photo


def camera_roll(count: int, seed: int) -> List[Shot]:
    """The owner's photos. The same seed always gives the same files, so a photo
    in Google Photos can turn up byte for byte in a chat, as it does in life."""
    rng = random.Random(f"camera-roll:{seed}")
    shots = []
    # One of each kind predates every chat, so there is always something to send
    moments = timeline(rng, 8, 2020, 2020) + timeline(rng, count - 8)
    for i, when in enumerate(moments):
        kind = ("heic", "live", "jpg", "video", "heic", "jpg", "png", "live")[i % 8]
        place = rng.choice(PLACES) if rng.random() < 0.7 else None
        name, key = f"IMG_{i + 1:04d}", f"roll-{seed}-{i}"
        if kind == "video":
            shots.append(Shot(f"{name}.MOV", when, place, video_bytes(key, ".mov", when=when)))
        elif kind == "png":  # screenshots carry no camera details
            shots.append(Shot(f"{name}.PNG", when, None, image_bytes(key, "PNG", (300, 640))))
        elif kind == "jpg":
            shots.append(Shot(f"{name}.JPG", when, place, image_bytes(key, camera=(when, place))))
        else:
            still = image_bytes(key, "HEIC", camera=(when, place))
            moving = video_bytes(key, ".mov", when=when) if kind == "live" else None
            shots.append(Shot(f"{name}.HEIC", when, place, still, moving))
    return shots


def taken_before(shots: List[Shot], when: datetime, pick: int) -> Shot:
    """A shot the owner already had at `when`. Nobody sends a photo early."""
    earlier = [s for s in shots if s.when < when]
    return earlier[pick % len(earlier)]


def add_standard_args(parser, default_output: str) -> None:
    parser.add_argument("output_dir", nargs="?", default=default_output, type=Path)
    parser.add_argument("--size", choices=SIZES, default="small")
    parser.add_argument("--seed", type=int, default=1)
