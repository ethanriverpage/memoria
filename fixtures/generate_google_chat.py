#!/usr/bin/env python3
"""
Synthetic Google Chat export (the "Google Chat" folder of a Takeout).

    python generate_google_chat.py [output_dir] [--size small|medium|large] [--seed N]

What real exports look like, and what this reproduces:
- Groups/ holds one folder per conversation, named "DM <id>" or "Space <id>".
  A DM has exactly two members, one of them the owner.
- Users/ holds one folder, for the owner, listing their memberships.
- Messages are in time order. Media-only messages have no "text" at all.
- Attachments sit beside messages.json as File-<name>. Two files with the same
  name share one export_name in the JSON but become name.png and name(1).png.
- "?account_id=" in the JSON is "_account_id=" on disk.
"""

import argparse
import random
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fixture_common import (
    CAPTIONS, FRIENDS, OWNER, SIZES, TEXTS, Person, Shot, add_standard_args,
    camera_roll, clock12, fresh_dir, image_bytes, make_uuid,
    taken_before, timeline, video_bytes, write_bytes, write_json,
)  # fmt: skip

ID_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def user(person: Person) -> dict:
    return {"name": person.name, "email": person.email, "user_type": "Human"}


def chat_time(when: datetime) -> str:
    return f"{when:%A, %B} {when.day}, {when.year} at {clock12(when)} UTC"


def generate_google_chat_fixture(
    output_dir: Path,
    size: str = "small",
    seed: int = 1,
    roll: Optional[List[Shot]] = None,
) -> None:
    """Write a Google Chat folder at `output_dir`."""
    out = fresh_dir(Path(output_dir))
    rng = random.Random(f"google-chat:{seed}")
    cfg = SIZES[size]
    roll = roll if roll is not None else camera_roll(cfg["camera_roll"], seed)
    photos = [s for s in roll if s.name.endswith(".JPG")]
    new_id = lambda n: "".join(rng.choices(ID_CHARS, k=n))  # noqa: E731

    # (folder, space name or None for a DM, other members)
    chats = [(f"DM {new_id(6)}AAAAE", None, [f]) for f in FRIENDS[: cfg["conversations"]]]
    chats.append((f"Space AAAA{new_id(7)}", "Project Team", FRIENDS[2:6]))
    chats.append((f"Space AAAA{new_id(7)}", "Group Chat", FRIENDS[:3]))  # never named

    files = 0
    for number, (folder_name, space, others) in enumerate(chats):
        folder = out / "Groups" / folder_name
        members = [OWNER, *others]
        info = {"name": space} if space else {}
        write_json(folder / "group_info.json", {**info, "members": [user(m) for m in members]})

        on_disk = defaultdict(int)
        messages = []
        for i, when in enumerate(timeline(rng, cfg["messages"])):
            key = f"gchat-{seed}-{number}-{i}"
            attachments = []
            if i % 6 == 1:
                attachments = [(f"{when:%Y-%m-%d}.png", image_bytes(key, "PNG", (320, 240)))]
            elif i == 2:  # two files with one name
                name = f"{when:%Y-%m-%d}.jpg"
                attachments = [(name, image_bytes(f"{key}-{n}")) for n in range(2)]
            elif i == 3:
                name = f"{rng.randrange(10**17, 10**18)}?account_id=3.jpg"
                attachments = [(name, image_bytes(key))]
            elif i == 4:
                attachments = [(f"{make_uuid(rng).lower()}.mov", video_bytes(key, ".mov"))]
            elif i == 5:
                shot = taken_before(photos, when, number)
                attachments = [(shot.name, shot.data)]
            elif i == 6:
                attachments = [("agenda.pdf", b"%PDF-1.4\n%%EOF\n")]

            topic = new_id(11)
            message = {"creator": user(rng.choice(members)), "created_date": chat_time(when)}
            text = rng.choice(CAPTIONS if attachments else TEXTS)
            if text:
                message["text"] = text
            if text.startswith("https://"):
                url = {"private_do_not_access_or_else_safe_url_wrapped_value": text}
                meta = {"title": "", "snippet": "", "image_url": "", "url": url}
                message["annotations"] = [
                    {"start_index": 0, "length": len(text), "url_metadata": meta}
                ]
            if attachments:
                message["attached_files"] = [
                    {"original_name": n, "export_name": f"File-{n}"} for n, _ in attachments
                ]
            message["topic_id"] = topic
            message["message_id"] = f"{folder_name.split()[1]}/{topic}/{topic}"
            messages.append(message)

            for name, data in attachments:
                stem, ext = f"File-{name}".replace("?", "_").rsplit(".", 1)
                copy = on_disk[name]
                on_disk[name] += 1
                write_bytes(folder / (f"{stem}({copy}).{ext}" if copy else f"{stem}.{ext}"), data)
                files += 1
        write_json(folder / "messages.json", {"messages": messages})

    membership = [
        {
            **({"group_name": space} if space else {}),
            "group_id": folder_name,
            "membership_state": "MEMBER_JOINED",
        }
        for folder_name, space, _ in chats
    ]
    owner_id = rng.randrange(10**20, 10**21)
    write_json(
        out / "Users" / f"User {owner_id}" / "user_info.json",
        {"user": user(OWNER), "membership_info": membership},
    )
    print(f"Google Chat: {len(chats)} conversations, {files} attachments -> {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a synthetic Google Chat export")
    add_standard_args(parser, f"google-{OWNER.handle}-20251007/Google Chat")
    a = parser.parse_args()
    generate_google_chat_fixture(a.output_dir, a.size, a.seed)
