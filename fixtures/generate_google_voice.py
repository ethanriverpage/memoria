#!/usr/bin/env python3
"""
Synthetic Google Voice export (the "Voice" folder of a Takeout).

    python generate_google_voice.py [output_dir] [--size small|medium|large] [--seed N]

What real exports look like, and what this reproduces:
- Calls/ is one flat folder with an HTML file per conversation, call or
  voicemail, named "<who> - Text - <UTC time>.html". <who> is a saved contact's
  name, or the number when there is no contact.
- Each <img src> has no file extension; the file on disk does.
- Message times carry a UTC offset.
"""

import argparse
import html
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fixture_common import (
    CAPTIONS, FRIENDS, OWNER, SIZES, TEXTS, Person, add_standard_args,
    audio_bytes, fresh_dir, image_bytes, timeline, write_bytes, write_text,
)  # fmt: skip

EASTERN = timezone(timedelta(hours=-5))


def card(person: Person, saved: bool = True) -> str:
    if person == OWNER:
        return f'<cite class="sender vcard"><a class="tel" href="tel:{OWNER.phone}"><abbr class="fn" title="">Me</abbr></a></cite>'
    name = html.escape(person.name) if saved else ""
    return f'<cite class="sender vcard"><a class="tel" href="tel:{person.phone}"><span class="fn">{name}</span></a></cite>'


def stamp(when: datetime) -> str:
    local = when.astimezone(EASTERN)
    iso = local.isoformat(timespec="milliseconds")
    shown = f"{local:%b} {local.day}, {local.year}, {local:%I:%M:%S %p} Eastern Time"
    return f'<abbr class="dt" title="{iso}">{shown}</abbr>'


def page(title: str, body: str, css: str = "hChatLog hfeed") -> str:
    return f"""<?xml version="1.0" ?>
<!DOCTYPE html PUBLIC '-//W3C//DTD XHTML 1.0 Strict//EN' 'http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd'>
<html xmlns="http://www.w3.org/1999/xhtml"><head><meta content="application/xhtml+xml;charset=utf-8" http-equiv="content-type" />
<title>{html.escape(title)}</title></head>
<body><div class="{css}">{body}</div></body></html>
"""


def generate_google_voice_fixture(output_dir: Path, size: str = "small", seed: int = 1) -> None:
    """Write a Voice folder at `output_dir`."""
    calls = fresh_dir(Path(output_dir)) / "Calls"
    rng = random.Random(f"google-voice:{seed}")
    count = SIZES[size]["conversations"]
    moments = timeline(rng, count + 3, 2016, 2020)
    files = 0

    def conversation(name: str, title: str, people, start: datetime, saved=True, head="") -> None:
        nonlocal files
        rows, attachment = [], 0
        for i in range(6):
            when = start + timedelta(minutes=3 * i, milliseconds=rng.randrange(1000))
            media = ""
            if i in (1, 4):
                attachment += 1
                src = f"{name}-{i + 1}-1"
                write_bytes(calls / f"{src}.jpg", image_bytes(f"gvoice-{seed}-{name}-{i}"))
                media = f'<div><img src="{html.escape(src)}" alt="Image MMS Attachment" /></div>'
                files += 1
            text = html.escape(rng.choice(CAPTIONS if media else TEXTS))
            sender = card(people[i % len(people)], saved)
            rows.append(f'<div class="message">{stamp(when)}:\n{sender}:\n<q>{text}</q>\n{media}</div>')
        write_text(calls / f"{name}.html", page(title, head + " ".join(rows)))

    for i in range(count):
        friend, start = FRIENDS[i], moments[i]
        saved = i % 2 == 1  # memoria detects Voice by a "+number - Text" file
        who = friend.name if saved else friend.phone
        name = f"{who} - Text - {start:%Y-%m-%dT%H_%M_%SZ}"
        conversation(name, f"Me to\n{friend.name if saved else ''}", [friend, OWNER], start, saved)

    start = moments[count]
    group = FRIENDS[:3]
    head = (
        '<div class="participants">Group conversation with:\n'
        + ", ".join(card(p) for p in group)
        + "</div>"
    )
    conversation(
        f"Group Conversation - {start:%Y-%m-%dT%H_%M_%SZ}",
        "Group Conversation", [*group, OWNER], start, head=head,
    )  # fmt: skip

    # Calls and voicemails share the folder but hold no conversation media
    for kind, when in (("Missed", moments[count + 1]), ("Voicemail", moments[count + 2])):
        name = f"{FRIENDS[0].name} - {kind} - {when:%Y-%m-%dT%H_%M_%SZ}"
        body = f"<span>{kind} call from\n</span>{card(FRIENDS[0])}\n{stamp(when)}"
        write_text(calls / f"{name}.html", page(f"{kind} call from {FRIENDS[0].name}", body, "haudio"))
        if kind == "Voicemail":
            write_bytes(calls / f"{name}.mp3", audio_bytes(f"gvoice-{seed}"))
    print(f"Google Voice: {count + 1} text conversations, {files} pictures -> {output_dir}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a synthetic Google Voice export")
    add_standard_args(parser, f"google-{OWNER.handle}-20251007/Voice")
    a = parser.parse_args()
    generate_google_voice_fixture(a.output_dir, a.size, a.seed)
