"""Small Instagram exports with invented people, for tests of the viewer's import."""

from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path
from typing import List, Optional, Tuple

# What the current exports link to if they don't have the file itself
REMOTE_FILE = "https://cdn.example.com/expired"


@dataclass
class Msg:
    """One message. `at` is "YYYY-MM-DD HH:MM"."""

    sender: str
    at: str
    text: Optional[str] = None
    photos: List[str] = field(default_factory=list)
    file_missing: bool = False  # A photo the export doesn't have
    link: Optional[str] = None  # A shared post
    # (emoji, name, time or None)
    reactions: List[Tuple[str, str, Optional[str]]] = field(default_factory=list)


@dataclass
class Chat:
    """One conversation folder."""

    folder: str
    title: str
    messages: List[Msg]
    participants: Optional[str] = None  # "Ana, Ben and Cleo", for groups
    box: str = "inbox"


def _date(at: str) -> str:
    return datetime.strptime(at, "%Y-%m-%d %H:%M").strftime("%b %d, %Y %I:%M %p")


def _message(message: Msg) -> str:
    media = "".join(f'<img src="photos/{name}"/>' for name in message.photos)
    if message.file_missing:
        media = f'<img src="{REMOTE_FILE}"/>'
    if message.link:
        media += (
            f'<div><a target="_blank" href="{message.link}">{message.link}</a></div>'
        )
    reactions = "".join(
        f"<li><span>{emoji}{escape(name)}"
        + (f"<span> ({_date(at)})</span>" if at else "")
        + "</span></li>"
        for emoji, name, at in message.reactions
    )
    return (
        '<div class="pam _3-95 _2ph- _a6-g uiBoxWhite noborder">'
        f'<h2 class="_3-95 _2pim _a6-h _a6-i">{escape(message.sender)}</h2>'
        f'<div class="_3-95 _a6-p"><div><div></div><div>{escape(message.text or "")}</div>'
        f"<div>{media}</div>"
        + (f'<div><ul class="_a6-q">{reactions}</ul></div>' if reactions else "")
        + f'</div></div><div class="_3-94 _a6-o">{_date(message.at)}</div></div>'
    )


def make_export(
    root: Path,
    name: str,
    chats: List[Chat],
    owner: Tuple[str, Optional[str]] = ("sam.example", "Sam Example"),
) -> Path:
    """
    Write an export, and return its folder.

    Args:
        root: Import folder of the viewer
        name: Folder name, such as instagram-sam-20230101
        chats: The conversations
        owner: Username and name of the owner, as the export gives them
    """
    export = root / "instagram" / name
    info = export / "personal_information" / "personal_information"
    info.mkdir(parents=True)
    rows = [("Username", owner[0]), ("Name", owner[1])]
    (info / "personal_information.html").write_text(
        "<table>"
        + "".join(
            f'<tr><td class="_a6_q">{label}<div><div>{escape(value)}</div></div></td></tr>'
            for label, value in rows
            if value
        )
        + "</table>",
        encoding="utf-8",
    )
    messages = export / "your_instagram_activity" / "messages"
    (messages / "inbox").mkdir(parents=True)
    for chat in chats:
        folder = messages / chat.box / chat.folder
        (folder / "photos").mkdir(parents=True)
        for message in chat.messages:
            for photo in message.photos:
                (folder / "photos" / photo).write_bytes(photo.encode())
        people = (
            f"<div>Participants: {escape(chat.participants)}</div>"
            if chat.participants
            else ""
        )
        (folder / "message_1.html").write_text(
            f"<html><head><title>{escape(chat.title)}</title></head><body>{people}"
            # Exports start with the newest message
            + "".join(
                _message(m)
                for m in sorted(chat.messages, key=lambda m: m.at, reverse=True)
            )
            + "</body></html>",
            encoding="utf-8",
        )
    return export
