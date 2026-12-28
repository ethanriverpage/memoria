"""Make zips like those from Snapchat. All data is made up."""

import json
import struct
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from tests.fixtures.media_samples import write_media_file

PHOTO = "2023-11-14_AAAAAAAA-1111-4111-8111-111111111111"
VIDEO = "2023-11-14_BBBBBBBB-2222-4222-8222-222222222222"
TIME = 1700000000


def date(time):
    return datetime.fromtimestamp(time, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def add(archive, name, content, time=TIME):
    info = zipfile.ZipInfo(name, (1999, 1, 1, 0, 0, 0))
    info.extra = struct.pack("<HHBi", 0x5455, 5, 1, time)
    archive.writestr(info, content)


def listed(time, kind="Image", location="1.5, -2.5"):
    return {
        "Date": date(time),
        "Media Type": kind,
        "Location": f"Latitude, Longitude: {location}",
    }


def media(folder, kind):
    path = folder / f"sample.{kind}"
    write_media_file(path, kind)
    content = path.read_bytes()
    path.unlink()
    return content


def make_export(folder: Path, memories_list=None, messages=True, memories=True) -> Path:
    """Write two zips: messages and a photo, and then its overlay and a video."""
    folder.mkdir(parents=True)
    jpg, png, mp4 = (media(folder, kind) for kind in ("jpg", "png", "mp4"))
    if memories_list is None:
        memories_list = [listed(TIME), listed(TIME + 60, "Video", "0.0, 0.0")]
    message = {
        "From": "blake",
        "Media Type": "MEDIA",
        "Created": date(TIME),
        "Content": "",
        "Conversation Title": None,
        "IsSender": False,
        "Created(microseconds)": TIME * 1000,
        "IsSaved": True,
        "Media IDs": "b~abc123",
    }
    mine = {**message, "From": "alexrivera", "IsSender": True, "Media IDs": "",
            "Media Type": "TEXT", "Content": "hello"}
    with zipfile.ZipFile(folder / "mydata~1.zip", "w") as archive:
        add(archive, "index.html", b"")
        if messages:
            history = {"blake": [message, mine]}
            add(archive, "json/chat_history.json", json.dumps(history))
            add(archive, "json/snap_history.json", "{}")
            add(archive, "chat_media/2023-11-14_b~abc123.jpg", jpg)
        if memories:
            content = json.dumps({"Saved Media": memories_list})
            add(archive, "json/memories_history.json", content)
            add(archive, f"memories/{PHOTO}-main.jpg", jpg)
            add(archive, "memories/memories.html", b"1")
    if memories:
        with zipfile.ZipFile(folder / "mydata~1-2.zip", "w") as archive:
            add(archive, f"memories/{PHOTO}-overlay.png", png)
            add(archive, f"memories/{VIDEO}-main.mp4", mp4, TIME + 60)
            add(archive, "memories/memories.html", b"2")
    return folder
