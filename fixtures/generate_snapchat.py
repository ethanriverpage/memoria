#!/usr/bin/env python3
"""
Synthetic Snapchat data: a "My Data" export, or a folder of saved Memories.

    python generate_snapchat.py [output_dir] [--type messages|memories]
                                [--size small|medium|large] [--seed N]

messages ("My Data")
- json/chat_history.json maps a conversation ID to its messages: the friend's
  username for a DM (no title), a UUID for a group.
- Pictures and videos have Media Type "MEDIA". Several files in one message are
  joined with " | ".
- chat_media/ names are <date>_b~<id>.<ext>, matching a Media ID, or
  <date>_media~zip-<UUID>.mp4, which matches nothing in the JSON.
- Overlays are separate <date>_overlay~zip-<UUID> files. The only link between a
  zip video, its overlay and its message is the file modification time, so copy
  these folders with a tool that keeps it (cp -p, rsync -a).
- snap_history.json has fewer fields and uses IMAGE / VIDEO.
- "Created(microseconds)" really holds milliseconds.

memories
- Snapchat only provides links to download each one. This is the folder layout
  memoria's guide asks for afterwards: memories/{media,overlays,metadata.json}.
"""

import argparse
import base64
import random
import struct
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fixture_common import (
    CAPTIONS, FRIENDS, OWNER, SIZES, TEXTS, Shot, add_standard_args,
    camera_roll, fresh_dir, image_bytes, make_uuid, overlay_bytes,
    taken_before, timeline, video_bytes, write_bytes, write_json, write_text,
)  # fmt: skip

PORTRAIT = (360, 640)


def scof(png: bytes) -> bytes:
    """Wrap a PNG in Snapchat's SCOF container: a 136-byte header, then the PNG."""
    header = bytearray(136)
    header[0:12] = b"\x14\x00\x00\x00SCOF\x00\x00\x0a\x00"
    struct.pack_into("<II", header, 0x50, *PORTRAIT)
    return bytes(header) + png


def generate_snapchat_messages(
    output_dir: Path, size: str = "small", seed: int = 1, roll: Optional[List[Shot]] = None
) -> None:
    out = fresh_dir(Path(output_dir))
    rng = random.Random(f"snapchat:{seed}")
    cfg = SIZES[size]
    roll = roll if roll is not None else camera_roll(cfg["camera_roll"], seed)
    photos = [s for s in roll if s.name.endswith(".JPG")]
    media = out / "chat_media"
    files = 0

    def media_id() -> str:
        raw = b"\x12\x24\x12\x15" + rng.randbytes(32)
        return "b~" + base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def save(when: datetime, name: str, data: bytes) -> None:
        nonlocal files
        files += 1
        write_bytes(media / f"{when:%Y-%m-%d}_{name}", data, when)

    friends = FRIENDS[: cfg["conversations"]]
    chats = [(p.handle, None, [p]) for p in friends]
    chats.append((make_uuid(rng).lower(), "Weekend Trip Planning", friends[:3]))

    chat_history, snap_history = {}, {}
    for number, (conversation, title, others) in enumerate(chats):
        people = [p.handle for p in others] + [OWNER.handle]
        messages, snaps = [], []
        for i, when in enumerate(timeline(rng, cfg["messages"])):
            key = f"snap-{seed}-{number}-{i}"
            sender = rng.choice(people)
            kind, text, ids = "TEXT", rng.choice(TEXTS), []
            if i % 6 == 1:
                kind, ids = "MEDIA", [media_id()]
                save(when, f"{ids[0]}.jpg", image_bytes(key, size=PORTRAIT))
            elif i == 2:
                kind, ids = "MEDIA", [media_id() for _ in range(3)]
                for n, one in enumerate(ids):
                    save(when, f"{one}.jpg", image_bytes(f"{key}-{n}", size=PORTRAIT))
            elif i % 12 == 3:  # a video with its overlay, tied only by time
                kind, ids = "MEDIA", [media_id()]
                save(when, f"media~zip-{make_uuid(rng)}.mp4", video_bytes(key, size=PORTRAIT))
                overlay = f"overlay~zip-{make_uuid(rng)}"
                if number == 0 and i == 3:
                    save(when, f"{overlay}.png", scof(overlay_bytes(key)))
                elif number % 2:
                    save(when, f"{overlay}.webp", overlay_bytes(key, "WEBP"))
                else:
                    save(when, f"{overlay}.png", overlay_bytes(key))
                save(when, f"thumbnail~zip-{make_uuid(rng)}.jpg", image_bytes(key, size=(90, 160)))
            elif i == 4:
                kind, ids = "MEDIA", [media_id()]
                save(when, f"{ids[0]}.jpg", taken_before(photos, when, number).data)
            elif i == 5 and number == 1:  # which overlay goes with which video?
                kind, ids = "MEDIA", [media_id(), media_id()]
                for n in range(2):
                    save(when, f"media~zip-{make_uuid(rng)}.mp4", video_bytes(f"{key}-{n}", size=PORTRAIT))
                    save(when, f"overlay~zip-{make_uuid(rng)}.png", overlay_bytes(f"{key}-{n}"))
            elif i == 6 and number == 0:  # listed, but the file is gone
                kind, ids = "MEDIA", [media_id()]
            elif i == 8:
                kind, text = "STICKER", ""
            elif i == 9:
                kind, text = "STATUSERASEDMESSAGE", ""
            if ids:
                text = rng.choice(CAPTIONS)

            common = {
                "Created": f"{when:%Y-%m-%d %H:%M:%S} UTC",
                "Conversation Title": title,
                "IsSender": sender == OWNER.handle,
                "Created(microseconds)": int(when.timestamp() * 1000) + rng.randrange(1000),
            }
            messages.append(
                {
                    "From": sender,
                    "Media Type": kind,
                    **common,
                    "Content": text,
                    "IsSaved": True,
                    "Media IDs": " | ".join(ids),
                }
            )
            if i % 4 == 0:
                snap = rng.choice(["IMAGE", "VIDEO"])
                snaps.append({"From": sender, "Media Type": snap, **common})
        chat_history[conversation] = messages[::-1]
        snap_history[conversation] = snaps[::-1]

    # Files no message mentions
    for n, when in enumerate(timeline(rng, 3, 2018, 2020)):
        save(when, f"{media_id()}.jpg", image_bytes(f"snap-orphan-{seed}-{n}", size=PORTRAIT))

    write_json(out / "json" / "chat_history.json", chat_history)
    write_json(out / "json" / "snap_history.json", snap_history)
    for name in ("chat_history", "snap_history"):
        write_text(out / "html" / f"{name}.html", f"<html><body><h1>{name}</h1></body></html>")
    write_text(out / "index.html", "<html><body><h1>My Data</h1></body></html>")
    print(f"Snapchat messages: {len(chats)} conversations, {files} media files -> {out}")


def generate_snapchat_memories(output_dir: Path, size: str = "small", seed: int = 1) -> None:
    out = fresh_dir(Path(output_dir)) / "memories"
    rng = random.Random(f"snapchat-memories:{seed}")
    entries = []
    (out / "overlays").mkdir(parents=True)
    for i, when in enumerate(timeline(rng, SIZES[size]["camera_roll"], 2018, 2022)):
        key, name = f"memory-{seed}-{i}", f"{when:%Y-%m-%d}_{make_uuid(rng)}"
        video = i % 4 == 3
        entry = {
            "date": f"{when:%Y-%m-%d %H:%M:%S} UTC",
            "media_type": "VIDEO" if video else "PHOTO",
            "media_filename": f"{name}-main.{'mp4' if video else 'jpg'}",
        }
        data = video_bytes(key, size=PORTRAIT) if video else image_bytes(key, size=PORTRAIT)
        write_bytes(out / "media" / entry["media_filename"], data, when)
        if i % 3 == 0:
            entry["overlay_filename"] = f"{name}-overlay.png"
            write_bytes(out / "overlays" / entry["overlay_filename"], overlay_bytes(key), when)
        entries.append(entry)
    write_json(out / "metadata.json", entries[::-1])
    print(f"Snapchat memories: {len(entries)} saved snaps -> {output_dir}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate synthetic Snapchat data")
    add_standard_args(parser, f"snapchat-{OWNER.handle}-20251017")
    parser.add_argument("--type", choices=["messages", "memories"], default="messages")
    a = parser.parse_args()
    make = generate_snapchat_messages if a.type == "messages" else generate_snapchat_memories
    make(a.output_dir, a.size, a.seed)
