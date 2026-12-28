#!/usr/bin/env python3
"""
Synthetic Discord data package.

    python generate_discord.py [output_dir] [--size small|medium|large] [--seed N]

What real packages look like, and what this reproduces:
- Only messages the owner sent are included.
- Messages/index.json maps channel ID to a readable name.
- IDs are snowflakes, so each message ID encodes the message's own timestamp.
- Attachments are never in the package, only space-separated CDN links.
- Channel types are DM, GROUP_DM, GUILD_TEXT and PUBLIC_THREAD. Channels you
  can no longer see keep only an id and type.

The links point at cdn.discordapp.com with invented IDs, so they cannot be
downloaded. Pass --offline-media to use file:// links to generated files
instead, which lets memoria process the attachments without a network.
"""

import argparse
import random
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fixture_common import (
    CAPTIONS, FRIENDS, OWNER, SIZES, TEXTS, UTC, Shot, add_standard_args,
    audio_bytes, camera_roll, fresh_dir, image_bytes, taken_before, timeline,
    video_bytes, write_bytes, write_json, write_text,
)  # fmt: skip

DISCORD_EPOCH_MS = 1420070400000
SERVERS = {
    "Weekend Hikers": ["general", "trip-photos"],
    "Homelab Corner": ["general", "show-off"],
}


def snowflake(when: datetime, rng: random.Random) -> int:
    ms = int(when.timestamp() * 1000) - DISCORD_EPOCH_MS
    return (ms << 22) | rng.getrandbits(22)


def generate_discord_fixture(
    output_dir: Path,
    size: str = "small",
    seed: int = 1,
    roll: Optional[List[Shot]] = None,
    offline_media: bool = False,
) -> None:
    out = fresh_dir(Path(output_dir))
    rng = random.Random(f"discord:{seed}")
    cfg = SIZES[size]
    roll = roll if roll is not None else camera_roll(cfg["camera_roll"], seed)
    photos = [s for s in roll if s.name.endswith((".JPG", ".PNG"))]
    old = lambda: snowflake(datetime(2019, rng.randint(1, 12), 5, tzinfo=UTC), rng)  # noqa: E731

    owner_id = str(old())
    friend_ids = {p: str(old()) for p in FRIENDS}
    server_ids = {name: str(old()) for name in SERVERS}

    # (channel.json, readable name for index.json)
    channels = []
    for friend in FRIENDS[: cfg["conversations"]]:
        info = {"type": "DM", "recipients": [friend_ids[friend], owner_id]}
        channels.append((info, f"Direct Message with {friend.handle}#0"))
    channels.append(({"type": "GROUP_DM"}, "None"))
    for server, names in SERVERS.items():
        guild = {"id": server_ids[server], "name": server}
        for name in names:
            info = {"type": "GUILD_TEXT", "name": name, "guild": guild}
            channels.append((info, f"{name} in {server}"))
        info = {"type": "PUBLIC_THREAD", "name": "Best lens for hikes?", "guild": guild}
        channels.append((info, f"Best lens for hikes? in {server}"))
    channels.append(({"type": "GUILD_TEXT"}, "Unknown channel"))

    index, links = {}, 0
    cdn = out.parent / f"_{out.name}-cdn"

    def attach(channel_id: str, when: datetime, name: str, data: bytes) -> str:
        nonlocal links
        links += 1
        path = f"attachments/{channel_id}/{snowflake(when, rng)}/{name}"
        if offline_media:
            write_bytes(cdn / path, data)
            return (cdn / path).resolve().as_uri()
        issued = int(when.timestamp())
        return (
            f"https://cdn.discordapp.com/{path}?ex={issued + 86400:x}"
            f"&is={issued:x}&hm={rng.getrandbits(256):064x}&"
        )

    for number, (info, readable) in enumerate(channels):
        channel_id = str(old())
        index[channel_id] = readable
        folder = out / "Messages" / f"c{channel_id}"
        write_json(folder / "channel.json", {"id": channel_id, **info})

        messages = []
        for i, when in enumerate(timeline(rng, cfg["messages"])):
            text, files = rng.choice(TEXTS), []
            key = f"discord-{seed}-{number}-{i}"
            if i % 6 == 1:
                files = [(f"photo_{i}.jpg", image_bytes(key))]
            elif i % 12 == 3:  # several files in one message
                files = [(f"image{n}.png", image_bytes(f"{key}-{n}", "PNG", (320, 240))) for n in range(3)]
            elif i % 12 == 4:  # shared from the camera roll
                shot = taken_before(photos, when, number)
                files = [(shot.name, shot.data)]
            elif i == 5:
                files = [("clip.mp4", video_bytes(key))]
            elif i == 6:
                files = [("SPOILER_ending.jpg", image_bytes(key))]
            elif i == 8:
                files = [("notes.pdf", b"%PDF-1.4\n%%EOF\n"), ("memo.mp3", audio_bytes(key))]
            elif i == 9:  # embed-only and system messages export as blanks
                text = ""
            if files:
                text = rng.choice(CAPTIONS)
            messages.append(
                {
                    "ID": snowflake(when, rng),
                    "Timestamp": f"{when:%Y-%m-%d %H:%M:%S}",
                    "Contents": text,
                    "Attachments": " ".join(
                        attach(channel_id, when, name, data) for name, data in files
                    ),
                }
            )
        write_json(folder / "messages.json", messages[::-1])

    write_json(out / "Messages" / "index.json", index)
    write_json(out / "Servers" / "index.json", {v: k for k, v in server_ids.items()})
    for name, server_id in server_ids.items():
        write_json(out / "Servers" / server_id / "guild.json", {"id": server_id, "name": name})
        write_json(out / "Servers" / server_id / "audit-log.json", [])
    write_json(
        out / "Account" / "user.json",
        {
            "id": owner_id,
            "username": OWNER.handle,
            "discriminator": 0,
            "global_name": OWNER.name,
            "email": OWNER.email,
            "verified": True,
            "avatar_hash": f"{rng.getrandbits(128):032x}",
            "settings": {"settings": {"appearance": {"theme": "DARK"}}},
            "connections": [],
            "relationships": [],
        },
    )
    write_bytes(out / "Account" / "avatar.png", image_bytes("discord-avatar", "PNG", (128, 128)))
    write_text(out / "README.txt", "This is your Discord data package.\n")
    print(f"Discord: {len(channels)} channels, {links} attachment links -> {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a synthetic Discord package")
    add_standard_args(parser, f"discord-{OWNER.handle}-20251204")
    parser.add_argument("--offline-media", action="store_true")
    a = parser.parse_args()
    generate_discord_fixture(a.output_dir, a.size, a.seed, offline_media=a.offline_media)
