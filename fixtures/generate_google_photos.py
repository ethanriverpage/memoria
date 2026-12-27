#!/usr/bin/env python3
"""
Synthetic Google Photos export (the "Google Photos" folder of a Takeout).

    python generate_google_photos.py [output_dir] [--size small|medium|large] [--seed N]

What real exports look like, and what this reproduces:
- Every item is in "Photos from <year>". Album folders hold extra, identical copies.
- Each item has a <file>.supplemental-metadata.json. The part before ".json" is
  cut to 46 characters, so long names lose some or all of that suffix. Media
  file names are cut to 51 characters.
- A second file with the same name becomes IMG_0001(1).JPG, while its sidecar is
  IMG_0001.JPG.supplemental-metadata(1).json.
- "-edited" copies have no sidecar. A few older items have none either.
- A Live Photo is a HEIC plus an MP4 that share the HEIC's sidecar.
- Unknown locations are 0.0, 0.0.
"""

import argparse
import random
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

from fixture_common import (
    OWNER, SIZES, Shot, add_standard_args, camera_roll, clock12, fresh_dir,
    image_bytes, make_uuid, video_bytes, write_bytes, write_json,
)  # fmt: skip

ALBUMS = [
    "Summer 2023", "Family Photos", "Hiking Trips", "Food Pics", "Concerts",
    "New Apartment", "Road Trip!", "Birthday Party", "Beach Weekend",
    "Work Events", "Dog Photos", "Winter 2022",
]  # fmt: skip


def google_time(when: datetime) -> dict:
    # Google puts a narrow no-break space before AM/PM
    clock = clock12(when).replace(" ", "\u202f")
    formatted = f"{when:%b} {when.day}, {when.year}, {clock} UTC"
    return {"timestamp": str(int(when.timestamp())), "formatted": formatted}


def geo(place) -> dict:
    lat, lng = (place[1], place[2]) if place else (0.0, 0.0)
    return {
        "latitude": lat,
        "longitude": lng,
        "altitude": 0.0,
        "latitudeSpan": 0.0,
        "longitudeSpan": 0.0,
    }


def media_name(title: str) -> str:
    """The name Takeout gives a file: at most 51 characters with extension."""
    stem, ext = title.rsplit(".", 1)
    return f"{stem[: 50 - len(ext)]}.{ext}"


def sidecar_name(title: str, copy: int = 0) -> str:
    name = f"{title}.supplemental-metadata"[:46]
    return f"{name}({copy}).json" if copy else f"{name}.json"


def generate_google_photos_fixture(
    output_dir: Path,
    size: str = "small",
    seed: int = 1,
    roll: Optional[List[Shot]] = None,
) -> None:
    """Write a Google Photos folder at `output_dir`."""
    out = fresh_dir(Path(output_dir))
    rng = random.Random(f"google-photos:{seed}")
    cfg = SIZES[size]
    roll = list(roll if roll is not None else camera_roll(cfg["camera_roll"], seed))

    # Saved from another app: a long name that Takeout has to cut
    base = roll[1].when + timedelta(days=1)
    long_name = f"{rng.randrange(10**10, 10**11)}__{make_uuid(rng)}.HEIC"
    roll.append(
        Shot(
            long_name, base, None,
            image_bytes(f"long-{seed}", "HEIC", camera=(base, None)),
            video_bytes(f"long-{seed}", ".mov", when=base),
        )
    )  # fmt: skip
    # Another phone's counter reached the same number in the same year
    first_jpg = next(s for s in roll if s.name.endswith(".JPG"))
    clash_when = first_jpg.when.replace(month=first_jpg.when.month % 12 + 1, day=3)
    roll.append(
        Shot(
            first_jpg.name, clash_when, None,
            image_bytes(f"clash-{seed}", camera=(clash_when, None)),
        )
    )  # fmt: skip

    used = defaultdict(int)  # (folder, title) -> copies so far
    written = 0

    def put(folder: Path, shot: Shot, sidecar: bool = True) -> None:
        nonlocal written
        copy = used[(folder, shot.name)]
        used[(folder, shot.name)] += 1
        stem, ext = media_name(shot.name).rsplit(".", 1)
        number = f"({copy})" if copy else ""
        write_bytes(folder / f"{stem}{number}.{ext}", shot.data)
        written += 1
        if shot.live_video:
            video = media_name(f"{shot.name.rsplit('.', 1)[0]}.MP4")
            stem, ext = video.rsplit(".", 1)
            write_bytes(folder / f"{stem}{number}.{ext}", shot.live_video)
            written += 1
        if not sidecar:
            return
        token = "".join(rng.choices("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz0123456789-_", k=60))
        write_json(
            folder / sidecar_name(shot.name, copy),
            {
                "title": shot.name,
                "description": "",
                "imageViews": str(rng.randrange(40)),
                "creationTime": google_time(shot.when + timedelta(hours=2)),
                "photoTakenTime": google_time(shot.when),
                "geoData": geo(shot.place),
                "geoDataExif": geo(shot.place),
                "url": f"https://photos.google.com/photo/AF1Qip{token}",
                "googlePhotosOrigin": {"mobileUpload": {"deviceType": "IOS_PHONE"}},
            },
        )

    for i, shot in enumerate(roll):
        folder = out / f"Photos from {shot.when.year}"
        put(folder, shot, sidecar=i != 4)
        if i % 12 == 2 and shot.name.endswith(".JPG"):
            edited = image_bytes(f"edit-{seed}-{i}", camera=(shot.when, shot.place))
            write_bytes(folder / f"{shot.name[:-4]}-edited.JPG", edited)
            written += 1

    names = ALBUMS[: cfg["albums"]]
    for i, title in enumerate(names):
        members = roll[i :: len(names)][:15]
        folder = out / title.replace("!", "_")  # Takeout swaps some characters
        for shot in members:
            put(folder, shot)
        write_json(
            folder / "metadata.json",
            {
                "title": title,
                "description": "",
                "access": "protected",
                "date": google_time(members[0].when),
                "geoData": geo(None),
            },
        )

    write_json(out / "print-subscriptions.json", {})
    write_json(out / "shared_album_comments.json", {})
    write_json(out / "user-generated-memory-titles.json", {})
    print(f"Google Photos: {written} files, {len(names)} albums -> {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a synthetic Google Photos export")
    add_standard_args(parser, f"google-{OWNER.handle}-20251007/Google Photos")
    a = parser.parse_args()
    generate_google_photos_fixture(a.output_dir, a.size, a.seed)
