#!/usr/bin/env python3
"""
Synthetic Instagram data: the official export, or an Instaloader download.

    python generate_instagram.py [output_dir] [--format current|legacy|instaloader]
                                 [--size small|medium|large] [--seed N]

These are three different things and never share a folder:

current / legacy (Instagram's own export, HTML)
- Each conversation is one message_1.html holding every message, newest first.
  Media is in photos/, videos/ and audio/ beside it, with numeric names.
- Senders appear by display name, including the owner's.
- Post captions, times and places are in posts_1.html and similar pages. There
  are no JSON files next to the media.
- Times have no time zone and are 8 hours behind UTC.
- With the same seed, legacy is an older export of the same account, made on
  2022-11-16.
- legacy (before 2023) keeps messages/ and content/ at the top level, uses <div>
  for the sender, and writes "Sep 22, 2017, 6:33 AM".

instaloader (third-party downloader)
- Flat folder of <UTC time>_UTC files. Every post has one .json.xz (really
  xz-compressed) and, if it had a caption, one .txt. Carousels number only the
  media: _1.jpg, _2.jpg.
"""

import argparse
import html
import json
import lzma
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from fixture_common import (
    CAPTIONS, FRIENDS, OWNER, PLACES, SIZES, TEXTS, Shot, add_standard_args,
    camera_roll, fresh_dir, image_bytes, taken_before, timeline, video_bytes,
    write_bytes, write_text,
)  # fmt: skip

EXPORT_TZ = timezone(timedelta(hours=-8))
LEGACY_EXPORT_DATE = datetime(2022, 11, 16, tzinfo=timezone.utc)
POST_CAPTIONS = [
    "Beautiful day! #sunshine #happy", "Throwback to this moment", "",
    "New favorite trail 🥾\n\nWorth every step #hiking", "Coffee & a view ☕",
]  # fmt: skip


def page(title: str, body: str) -> str:
    return (
        '<html><head><meta http-equiv="Content-Type" content="text/html; charset=UTF-8" />'
        f'<title>{html.escape(title)}</title></head><body class="_5vb_ _2yq _a7o5">'
        f'<div class="_a705"><div class="_3-8y _3-95 _a70a"><h1 class="_a70e">'
        f'{html.escape(title)}</h1></div><main class="_a706" role="main">{body}</main>'
        "</div></body></html>"
    )


class Style:
    """The differences between the two official export formats."""

    def __init__(self, legacy: bool):
        self.legacy = legacy
        # An export holds nothing newer than the day it was made
        self.cutoff = LEGACY_EXPORT_DATE if legacy else datetime.max.replace(tzinfo=timezone.utc)
        self.heading = "div" if legacy else "h2"
        self.messages = "messages" if legacy else "your_instagram_activity/messages"
        self.posts = "content" if legacy else "your_instagram_activity/media"

    def time(self, when: datetime) -> str:
        t = when.astimezone(EXPORT_TZ)
        clock = f"{t.hour % 12 or 12}:{t:%M}"
        if self.legacy:
            return f"{t:%b} {t.day}, {t.year}, {clock} {t:%p}"
        return f"{t:%b %d, %Y} {clock} {t:%p}".replace("AM", "am").replace("PM", "pm")

    def block(self, heading: str, content: str, when: datetime) -> str:
        title = ""
        if heading:
            tag = self.heading
            title = f'<{tag} class="_3-95 _2pim _a6-h _a6-i">{html.escape(heading)}</{tag}>'
        return (
            f'<div class="pam _3-95 _2ph- _a6-g uiBoxWhite noborder">{title}'
            f'<div class="_3-95 _a6-p">{content}</div>'
            f'<div class="_3-94 _a6-o">{self.time(when)}</div></div>'
        )


def media_tag(path: str) -> str:
    if path.endswith(".mp4"):
        return (
            f'<video src="{path}" controls="1" class="_a6_o _3-96">'
            f'<a target="_blank" href="{path}"><div>Click for video:</div></a></video>'
        )
    return (
        f'<a target="_blank" href="{path}"><img src="{path}" class="_a6_o _3-96" /></a>'
    )


def table_row(label: str, value: str) -> str:
    return (
        '<tr><td colspan="2" class="_2pin _a6_q">'
        f'<div class="_a6-q">{label}</div><div><div class="_a6-q">{value}</div></div></td></tr>'
    )


def _messages(out: Path, style: Style, rng: random.Random, cfg: dict, seed: int, roll) -> int:
    photos = [s for s in roll if s.name.endswith(".JPG")]
    media_id = lambda: rng.randrange(10**14, 10**16)  # noqa: E731
    friends = FRIENDS[: cfg["conversations"]]
    a, b, c = FRIENDS[:3]

    # (folder, page title, senders)
    chats = [(f"{p.handle}_{media_id()}", p.name, [p.name, OWNER.name]) for p in friends]
    chats.append(
        (
            f"{a.handle}{b.handle}and{c.handle}_{media_id()}".replace("_", "", 2),
            f"{a.name}, {b.name} and {c.name}",
            [a.name, b.name, c.name, OWNER.name],
        )
    )
    chats.append((f"instagramuser_{media_id()}", "Instagram User", ["Instagram User", OWNER.name]))

    files = 0
    for number, (folder, title, senders) in enumerate(chats):
        base = f"{style.messages}/inbox/{folder}"
        blocks = []

        def save(kind: str, ext: str, data: bytes, when: datetime) -> str:
            nonlocal files
            path = f"{base}/{kind}/{media_id()}.{ext}"
            if when < style.cutoff:
                write_bytes(out / path, data, when)
                files += 1
            return path

        for i, when in enumerate(timeline(rng, cfg["messages"])):
            key = f"insta-dm-{seed}-{number}-{i}"
            text, paths, extra = rng.choice(TEXTS), [], ""
            if i % 6 == 1:
                paths = [save("photos", "jpg", image_bytes(key), when)]
            elif i == 2:
                paths = [save("photos", "jpg", image_bytes(f"{key}-{n}"), when) for n in range(2)]
            elif i == 3:
                paths = [save("videos", "mp4", video_bytes(key), when)]
            elif i == 4:
                paths = [save("photos", "jpg", taken_before(photos, when, number).data, when)]
            elif i == 5:
                text = "Liked a message"
            elif i == 6 and number == 0:  # expired: in the page, not on disk
                paths = [f"{base}/photos/{media_id()}.jpg"]
            elif i == 8:
                extra = f'<ul class="_a6-q"><li><span>❤️{html.escape(senders[0])}</span></li></ul>'
            if paths:
                text = rng.choice(CAPTIONS)
            tags = "".join(f"<div>{media_tag(p)}</div>" for p in paths)
            content = f"<div><div></div><div>{html.escape(text)}</div><div>{tags}</div><div>{extra}</div></div>"
            sender = rng.choice(senders)
            if when < style.cutoff:
                blocks.append(style.block(sender, content, when))
        header = ""
        if len(senders) > 2:
            header = f'<div class="pam _3-95 _2ph- _a6-g uiBoxWhite noborder"><h2 class="_a6-h">Participants: {html.escape(title)}</h2></div>'
        write_text(out / base / "message_1.html", page(title, header + "".join(blocks[::-1])))
    write_text(out / style.messages / "chats.html", page("Chats", ""))
    write_text(out / style.messages / "secret_conversations.html", page("Secret conversations", ""))
    return files


def _public_media(out: Path, style: Style, rng: random.Random, cfg: dict, seed: int) -> int:
    posts = cfg["camera_roll"] // 2
    # legacy exports kept Reels under IGTV
    reels = ("igtv", "igtv_videos") if style.legacy else ("reels", "reels")
    kinds = [
        ("posts", "posts_1", posts),
        ("archived_posts", "archived_posts", max(2, posts // 4)),
        ("stories", "stories", max(2, posts // 3)),
        (*reels, 2),
        ("profile", "profile_photos", 1),
    ]
    files = 0
    for folder, page_name, count in kinds:
        blocks = []
        for i, when in enumerate(timeline(rng, count)):
            carousel = folder == "posts" and i % 5 == 2
            is_video = folder in ("reels", "igtv") or (folder != "profile" and i % 5 == 4)
            paths = []
            for n in range(3 if carousel else 1):
                key = f"insta-{folder}-{seed}-{i}-{n}"
                data = video_bytes(key) if is_video else image_bytes(key, size=(540, 540))
                month = when.astimezone(EXPORT_TZ).strftime("%Y%m")
                name = f"{rng.randrange(10**16, 10**17)}.{'mp4' if is_video else 'jpg'}"
                paths.append(f"media/{folder}/{month}/{name}")
                if when < style.cutoff:
                    write_bytes(out / paths[-1], data, when)
                    files += 1
            content = "".join(f"<div>{media_tag(p)}</div>" for p in paths)
            if folder == "posts" and i % 3 == 0:
                _, lat, lng = rng.choice(PLACES)
                rows = table_row("Latitude", f"{lat:.4f}") + table_row("Longitude", f"{lng:.4f}")
                content += f'<table style="table-layout: fixed;">{rows}</table>'
            caption = "" if folder == "profile" else POST_CAPTIONS[i % len(POST_CAPTIONS)]
            if when < style.cutoff:
                blocks.append(style.block(caption, content, when))
        write_text(out / style.posts / f"{page_name}.html", page(page_name, "".join(blocks[::-1])))
    return files


def generate_official_export(
    output_dir: Path, size: str, seed: int, roll: Optional[List[Shot]], legacy: bool
) -> None:
    out = fresh_dir(Path(output_dir))
    rng = random.Random(f"instagram:{seed}")  # not the format, so both match
    cfg, style = SIZES[size], Style(legacy)
    roll = roll if roll is not None else camera_roll(cfg["camera_roll"], seed)

    cells = {"Email": OWNER.email, "Username": OWNER.handle, "Name": OWNER.name}
    rows = "".join(
        f'<tr><td colspan="2" class="_2pin _a6_q">{k}<div><div>{v}</div></div></td></tr>'
        for k, v in cells.items()
    )
    info = page(
        "Personal information",
        '<div class="pam _3-95 _2ph- _a6-g uiBoxWhite noborder"><div class="_a6-p">'
        f'<table style="table-layout: fixed;">{rows}</table></div></div>',
    )
    folder = out / "personal_information"
    if not legacy:
        folder = folder / "personal_information"
    write_text(folder / "personal_information.html", info)
    write_text(out / ("index.html" if legacy else "start_here.html"), page("Your information", ""))

    direct = _messages(out, style, rng, cfg, seed, roll)
    public = _public_media(out, style, rng, cfg, seed)
    name = "legacy" if legacy else "current"
    print(f"Instagram ({name}): {direct} message files, {public} post files -> {out}")


def generate_instaloader_download(output_dir: Path, size: str = "small", seed: int = 1) -> None:
    out = fresh_dir(Path(output_dir))
    rng = random.Random(f"instaloader:{seed}")
    count = SIZES[size]["camera_roll"] // 2
    owner_id = str(rng.randrange(10**9, 10**10))

    def save_json(path: Path, node_type: str, node: dict) -> None:
        tool = {"version": "4.13", "node_type": node_type}
        raw = json.dumps({"instaloader": tool, "node": node}, ensure_ascii=False)
        write_bytes(path, lzma.compress(raw.encode("utf-8")))

    for i, when in enumerate(timeline(rng, count, 2016, 2020)):
        base = f"{when:%Y-%m-%d_%H-%M-%S}_UTC"
        kind = {2: "GraphSidecar", 4: "GraphVideo"}.get(i % 5, "GraphImage")
        key = f"instaloader-{seed}-{i}"
        if kind == "GraphSidecar":
            for n in range(1, 4):
                write_bytes(out / f"{base}_{n}.jpg", image_bytes(f"{key}-{n}", size=(540, 540)), when)
        else:  # a video also gets a cover picture with the same name
            write_bytes(out / f"{base}.jpg", image_bytes(key, size=(540, 540)), when)
        if kind == "GraphVideo":
            write_bytes(out / f"{base}.mp4", video_bytes(key), when)
        caption = POST_CAPTIONS[i % len(POST_CAPTIONS)]
        if caption:
            write_text(out / f"{base}.txt", caption)
        node = {
            "__typename": kind,
            "id": str(rng.randrange(10**18, 10**19)),
            "shortcode": "".join(rng.choices("ABCDEFGHabcdefgh0123456789-_", k=11)),
            "dimensions": {"height": 540, "width": 540},
            "is_video": kind == "GraphVideo",
            "taken_at_timestamp": int(when.timestamp()),
            "edge_media_to_caption": {"edges": [{"node": {"text": caption}}] if caption else []},
            "owner": {"id": owner_id, "username": OWNER.handle, "full_name": OWNER.name},
            "location": None,
        }
        save_json(out / f"{base}.json.xz", "Post", node)
    write_text(out / "id", owner_id + "\n")
    save_json(
        out / f"{OWNER.handle}_{owner_id}.json.xz", "Profile",
        {"id": owner_id, "username": OWNER.handle, "full_name": OWNER.name},
    )  # fmt: skip
    print(f"Instaloader: {count} posts -> {out}")


def generate_instagram_fixture(
    output_dir: Path,
    size: str = "small",
    seed: int = 1,
    roll: Optional[List[Shot]] = None,
    fmt: str = "current",
) -> None:
    if fmt == "instaloader":
        generate_instaloader_download(output_dir, size, seed)
    else:
        generate_official_export(output_dir, size, seed, roll, legacy=fmt == "legacy")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate synthetic Instagram data")
    add_standard_args(parser, f"instagram-{OWNER.handle}-20251007")
    parser.add_argument("--format", choices=["current", "legacy", "instaloader"], default="current")
    a = parser.parse_args()
    generate_instagram_fixture(a.output_dir, a.size, a.seed, fmt=a.format)
