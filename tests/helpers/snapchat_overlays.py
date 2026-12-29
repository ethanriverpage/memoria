"""A Snapchat export with messages whose overlays can't be matched by their time.

Can be made by hand as well, to try the page for them:

    python -m tests.helpers.snapchat_overlays DEST
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from PIL import Image, ImageDraw

SIZE = (180, 320)


def _uuid(number: int) -> str:
    return f"{number:08x}-0000-4000-8000-000000000000"


class SnapchatExport:
    """Builds an export message by message."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._media = folder / "chat_media"
        self._media.mkdir(parents=True)
        (folder / "json").mkdir()
        self._chats: Dict[str, List[dict]] = {}
        self._made = 0

    def video(self, time: str, color: str, seconds: int = 1) -> str:
        """Add a video and return its media ID."""
        self._made += 1
        id = f"b~VIDEO{self._made:04d}"
        path = self._media / f"{time[:10]}_{id}.mp4"
        width, height = SIZE
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi"]
            + ["-i", f"testsrc=s={width}x{height}:r=10:d={seconds}"]
            + ["-vf", f"drawbox=c={color}@0.8:t=fill"]
            + ["-metadata", f"comment={id}", "-pix_fmt", "yuv420p", str(path)],
            check=True,
        )
        self._set_time(path, time)
        return id

    def overlay(self, time: str, text: str, color: str = "white", scof=False) -> Path:
        """Add an overlay with a caption."""
        self._made += 1
        path = self._media / f"{time[:10]}_overlay~{_uuid(self._made)}.png"
        image = Image.new("RGBA", SIZE, (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 140, SIZE[0], 180), fill=(0, 0, 0, 160))
        draw.text((SIZE[0] / 2, 160), text, fill=color, anchor="mm")
        image.save(path)
        if scof:
            path.write_bytes(b"\0\0\0\0SCOF".ljust(136, b"\0") + path.read_bytes())
        self._set_time(path, time)
        return path

    def message(
        self,
        chat: str,
        time: str,
        media: List[str],
        text: str = "",
        sender: str = "bea",
        title: Optional[str] = None,
    ) -> None:
        self._chats.setdefault(chat, []).append(
            {
                "From": sender,
                "Media Type": "MEDIA",
                "Created": f"{time} UTC",
                "Content": text,
                "Conversation Title": title,
                "IsSender": sender == "alexrivera",
                "Media IDs": " | ".join(media),
            }
        )

    def save(self) -> Path:
        folder = self.folder / "json"
        (folder / "chat_history.json").write_text(json.dumps(self._chats))
        (folder / "snap_history.json").write_text("{}")
        return self.folder

    @staticmethod
    def _set_time(path: Path, time: str) -> None:
        moment = datetime.strptime(time, "%Y-%m-%d %H:%M:%S")
        seconds = moment.replace(tzinfo=timezone.utc).timestamp()
        os.utime(path, (seconds, seconds))


def make_unclear_export(folder: Path, seconds: int = 1) -> Path:
    """Make an export with three cases, one of them sent to two chats."""
    export = SnapchatExport(folder / "snapchat-alexrivera-20240601")
    first, second, third = (
        "2024-03-01 10:30:45",
        "2024-04-02 18:05:00",
        "2024-05-03 09:15:30",
    )
    videos = [export.video(first, c, seconds) for c in ("red", "blue")]
    export.overlay(first, "on the red one")
    export.overlay(first, "on the blue one", scof=True)
    export.message("bea", first, videos, "Look at this")

    videos = [export.video(second, c, seconds) for c in ("green", "orange")]
    export.overlay(second, "only on orange")
    group = "0a0a0a0a-0000-4000-8000-000000000000"
    export.message("carl", second, videos, sender="alexrivera")
    export.message(group, second, videos, sender="alexrivera", title="Hiking")

    videos = [export.video(third, "purple", seconds)]
    export.overlay(third, "right")
    export.overlay(third, "wrong")
    export.message("bea", third, videos)

    # This one is clear
    clear = "2024-05-04 09:00:00"
    export.message("bea", clear, [export.video(clear, "gray", seconds)])
    export.overlay(clear, "clear")
    return export.save()


if __name__ == "__main__":
    print(make_unclear_export(Path(sys.argv[1]), seconds=4))
