#!/usr/bin/env python3
"""
Generate one synthetic export per platform, named the way memoria expects.

    python generate_all.py [output_dir] [--size small|medium|large] [--seed N]
                           [--offline-media]

The same seed always describes the same data. The exports share one camera
roll, so some photos appear in several of them, as they do in real life.
"""

import argparse
from pathlib import Path

from fixture_common import OWNER, SIZES, add_standard_args, camera_roll, write_json
from generate_discord import generate_discord_fixture
from generate_google_chat import generate_google_chat_fixture
from generate_google_photos import generate_google_photos_fixture
from generate_google_voice import generate_google_voice_fixture
from generate_imessage import generate_imessage_fixture
from generate_instagram import generate_instagram_fixture
from generate_snapchat import generate_snapchat_memories, generate_snapchat_messages


def generate_all(out: Path, size: str, seed: int, offline_media: bool) -> None:
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} already exists. Remove it or choose another folder.")
    who = OWNER.handle
    roll = camera_roll(SIZES[size]["camera_roll"], seed)
    args = {"size": size, "seed": seed, "roll": roll}

    # One Google export holds every Google service
    google = out / f"google-{who}-20251007"
    generate_google_photos_fixture(google / "Google Photos", **args)
    generate_google_chat_fixture(google / "Google Chat", **args)
    generate_google_voice_fixture(google / "Voice", size, seed)
    profile = {
        "name": {"givenName": OWNER.first, "formattedName": OWNER.name},
        "displayName": OWNER.name,
        "emails": [{"value": OWNER.email}],
    }
    write_json(google / "Profile" / "Profile.json", profile)

    generate_discord_fixture(
        out / f"discord-{who}-20251204", **args, offline_media=offline_media
    )
    generate_imessage_fixture(out / "imessage-iph13p-20251101", **args, source="iphone")
    generate_imessage_fixture(out / "imessage-mac-20251202", **args, source="mac")
    generate_instagram_fixture(out / f"instagram-{who}-20221116", **args, fmt="legacy")
    generate_instagram_fixture(out / f"instagram-{who}-20251007", **args, fmt="current")
    generate_instagram_fixture(out / f"instagram-{who}-20210105", **args, fmt="instaloader")
    generate_snapchat_messages(out / f"snapchat-{who}-20251017", **args)
    generate_snapchat_memories(out / f"snapchat-{who}-20240610", size, seed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate every synthetic export")
    add_standard_args(parser, "exports")
    parser.add_argument(
        "--offline-media",
        action="store_true",
        help="make Discord attachments local files so memoria can process them",
    )
    a = parser.parse_args()
    generate_all(a.output_dir, a.size, a.seed, a.offline_media)
