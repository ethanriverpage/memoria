"""A later run into the same output folder must not replace other files."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from PIL import Image

from common.files.written import RECORD_NAME
from common.upload.media_hash import read_media
from processors.discord import processor as discord
from processors.google_chat import processor as google_chat
from processors.google_photos import processor as google_photos
from processors.google_voice import processor as google_voice
from processors.imessage import processor as imessage
from processors.instagram_messages import processor as instagram_messages
from processors.instagram_public_media import processor as instagram_public_media
from processors.snapchat_memories import processor as snapchat_memories
from processors.snapchat_messages import processor as snapchat_messages
from tests.helpers.media import video

pytestmark = pytest.mark.skipif(
    shutil.which("exiftool") is None, reason="exiftool not installed"
)

DATE = "2021-01-02T12:00:00Z"

# module and export_info of the processors that read conversations
CHATS = {
    "discord": (discord, {"platform": "Discord"}),
    "google_chat": (google_chat, {"platform": "Google", "service": "chat"}),
    "google_voice": (google_voice, {"platform": "Google", "service": "voice"}),
    "imessage": (imessage, {"platform": "iMessage"}),
    "instagram_messages": (
        instagram_messages,
        {"platform": "Instagram", "service": "messages"},
    ),
    "snapchat_messages": (
        snapchat_messages,
        {"platform": "Snapchat", "service": "messages"},
    ),
}
LISTS = {
    "google_photos": (
        google_photos,
        {"platform": "Google", "service": "photos"},
        "media_files",
    ),
    "instagram_public_media": (
        instagram_public_media,
        {"platform": "Instagram", "service": "public-media"},
        "media",
    ),
    "snapchat_memories": (
        snapchat_memories,
        {"platform": "Snapchat", "service": "memories"},
        "media_files",
    ),
}
ALL = [*CHATS, *LISTS]

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def make_picture(path, color, size=(16, 16), kind=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format=kind, quality=95)
    return path


def run(tmp_path, name, *pictures, overlays=None, manifest=None, folder="output"):
    """Process pictures as one export. Returns the output folder."""
    from common.dedup.hashing import compute_content_hash

    names = [path.name for path in pictures]
    assert len(set(names)) == len(names)
    hashes = {n: compute_content_hash(p) for n, p in zip(names, pictures)}
    items = [
        {
            "id": n,
            "sender": "Alex",
            "timestamp": DATE,
            "created": DATE,
            "primary_created": DATE,
            "content": "",
            "media_type": "posts",
            "media_files": [n],
            "source_paths": {n: str(path)},
        }
        for n, path in zip(names, pictures)
    ]
    if name in CHATS:
        module, info = CHATS[name]
        chat = {
            "id": "1",
            "type": "dm",
            "title": "Sam",
            "conversation_name": "Sam",
            "conversation_title": "Sam",
            "messages": items,
        }
        for i, item in enumerate(items):
            if overlays:
                item["overlay_source_path"] = str(overlays[i])
        by_id = name in ("discord", "snapchat_messages", "imessage")
        content = {"conversations": {"1": chat} if by_id else [chat]}
    else:
        module, info, key = LISTS[name]
        if name != "instagram_public_media":
            items = [
                {
                    "filename": n,
                    "source_path": str(path),
                    "content_hash": hashes[n],
                    "capture_timestamp": DATE,
                    "date": DATE,
                    "albums": [],
                    **({"overlay_source_path": str(overlays[i])} if overlays else {}),
                }
                for i, (n, path) in enumerate(zip(names, pictures))
            ]
        content = {key: items}

    working = tmp_path / f"working{len(list(tmp_path.glob('working*')))}"
    working.mkdir()
    (working / "metadata.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "export_info": {
                    **info,
                    "export_path": str(tmp_path),
                    "export_username": "alex",
                    "processed_date": "2021-04-01",
                },
                "file_hashes": hashes,
                **content,
            }
        )
    )
    output = tmp_path / folder
    as_path = name in ("discord", "imessage") or name.startswith("snapchat")
    process = getattr(module, "process_logic", None) or module._process_preprocessed
    if name == "imessage":
        working = [working]
    assert process(
        *((working, output) if as_path else (str(working), str(output))),
        threads=1,
        **({} if manifest is None else {"dedup_manifest": manifest}),
    )
    return output


def written(output):
    """The files in the output, by name, with their main color."""
    colors = {"R": 0, "G": 1, "B": 2}
    found = {}
    for path in sorted(output.rglob("*")):
        if path.suffix in (".jpg", ".png"):
            with Image.open(path) as image:
                pixel = image.convert("RGB").getpixel((2, 2))
            found[path.name] = max(colors, key=lambda c: pixel[colors[c]])
    return found


def forget(output):
    """Leave the output as versions without a record did."""
    records = list(output.rglob(RECORD_NAME))
    assert records
    for path in records:
        path.unlink()


@pytest.mark.parametrize("name", ALL)
def test_different_photo_is_kept(tmp_path, name):
    red = make_picture(tmp_path / "a/p.jpg", RED)
    green = make_picture(tmp_path / "b/x.jpg", GREEN)

    first = written(run(tmp_path, name, red))
    second = written(run(tmp_path, name, green))

    assert list(first.values()) == ["R"]
    assert first.items() <= second.items()
    assert sorted(second.values()) == ["G", "R"]


@pytest.mark.parametrize("recorded", [True, False])
@pytest.mark.parametrize("name", ALL)
def test_same_photos_are_not_written_again(tmp_path, name, recorded):
    red = make_picture(tmp_path / "a/p.jpg", RED)
    green = make_picture(tmp_path / "a/q.jpg", GREEN)
    blue = make_picture(tmp_path / "a/r.jpg", BLUE)

    output = run(tmp_path, name, red, green)
    first = written(output)
    if not recorded:
        forget(output)
    # In another order, and with a new photo in front
    second = written(run(tmp_path, name, blue, green, red))

    assert sorted(first.values()) == ["G", "R"]
    assert first.items() <= second.items()
    assert sorted(second.values()) == ["B", "G", "R"]


@pytest.mark.parametrize("recorded", [True, False])
def test_corrected_extension_is_not_written_again(tmp_path, recorded):
    wrong = make_picture(tmp_path / "a/p.jpg", RED, kind="PNG")
    other = make_picture(tmp_path / "b/x.jpg", GREEN, kind="PNG")

    output = run(tmp_path, "google_chat", wrong)
    first = written(output)
    assert list(first.values()) == ["R"]
    if not recorded:
        forget(output)

    assert written(run(tmp_path, "google_chat", wrong)) == first
    both = written(run(tmp_path, "google_chat", other))
    assert first.items() <= both.items()
    assert sorted(both.values()) == ["G", "R"]
    assert written(run(tmp_path, "google_chat", other, wrong)) == both


@pytest.mark.parametrize("name", ["google_chat", "imessage"])
def test_corrected_extension_with_two_numbers(tmp_path, name):
    """The corrected name was taken, so that the file got a second number."""
    pictures = [
        make_picture(tmp_path / "a/1.png", RED),
        make_picture(tmp_path / "a/2.png", GREEN),
        make_picture(tmp_path / "a/3.jpg", BLUE),
        make_picture(tmp_path / "a/4.jpg", (255, 255, 0), kind="PNG"),
        make_picture(tmp_path / "a/5.jpg", (0, 255, 255), kind="PNG"),
    ]
    first = written(run(tmp_path, name, *pictures))
    assert len(first) == 5
    assert any(Path(n).stem.count("_") > 1 for n in first)

    assert written(run(tmp_path, name, *pictures)) == first
    assert written(run(tmp_path, name, *pictures[::-1])) == first

    # Another export in the same folder
    more = [
        make_picture(tmp_path / "b/1.jpg", (255, 0, 255), kind="PNG"),
        make_picture(tmp_path / "b/2.jpg", (0, 0, 0), kind="PNG"),
    ]
    both = written(run(tmp_path, name, *more))
    assert first.items() <= both.items() and len(both) == 7
    for pictures in ([*pictures, *more], [*more, *pictures], more):
        assert written(run(tmp_path, name, *pictures)) == both


@pytest.mark.parametrize("name", ["snapchat_messages", "snapchat_memories"])
def test_videos_with_overlays_are_the_same_media(tmp_path, name):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    film = video(tmp_path / "a/p.mp4", 1)
    overlays = []
    for i in range(2):
        overlays.append(tmp_path / f"overlay{i}.png")
        Image.new("RGBA", (64, 48), (0, 255 * i, 0, 255)).save(overlays[-1])

    def process(overlay, folder):
        """Returns the SHA-256 and the media hash of each video."""
        output = run(tmp_path, name, film, overlays=[overlay], folder=folder)
        assert not list(output.rglob(".*.mkv"))
        videos = list(output.rglob("*.mkv"))
        media = read_media(videos, show_progress=False)
        return {
            hashlib.sha256(p.read_bytes()).hexdigest(): media[p].hash for p in videos
        }

    first = process(overlays[0], "output")
    again = process(overlays[0], "output")
    elsewhere = process(overlays[0], "another")
    assert len(first) == len(again) == len(elsewhere) == 1
    assert first.keys() != again.keys()  # Encoded again
    assert [*first.values()] == [*again.values()] == [*elsewhere.values()]

    other = process(overlays[1], "third")
    assert None not in other.values()
    assert [*other.values()] != [*first.values()]


@pytest.mark.parametrize("name", ["snapchat_messages", "snapchat_memories"])
def test_photos_with_overlays(tmp_path, name):
    red = make_picture(tmp_path / "a/p.jpg", RED)
    overlays = []
    for i, color in enumerate([(0, 255, 0, 255), (0, 0, 255, 255)]):
        overlays.append(tmp_path / f"overlay{i}.png")
        Image.new("RGBA", (16, 16), color).save(overlays[-1])

    first = written(run(tmp_path, name, red, overlays=overlays[:1]))
    assert list(first.values()) == ["G"]
    assert written(run(tmp_path, name, red, overlays=overlays[:1])) == first

    # The same photo with another overlay is another picture
    second = written(run(tmp_path, name, red, overlays=overlays[1:]))
    assert first.items() <= second.items()
    assert sorted(second.values()) == ["B", "G"]


@pytest.mark.parametrize("recorded", [True, False])
def test_names_with_hashes_are_reused(tmp_path, recorded):
    red = make_picture(tmp_path / "a/p.jpg", RED)
    green = make_picture(tmp_path / "b/x.jpg", GREEN)

    output = run(tmp_path, "google_chat", red, manifest={})
    first = written(output)
    if not recorded:
        forget(output)

    assert written(run(tmp_path, "google_chat", red, manifest={})) == first
    second = written(run(tmp_path, "google_chat", green, manifest={}))
    assert first.items() <= second.items() and len(second) == 2


def test_damaged_record_loses_nothing(tmp_path):
    red = make_picture(tmp_path / "a/p.jpg", RED)
    green = make_picture(tmp_path / "b/x.jpg", GREEN)
    output = run(tmp_path, "google_chat", red)
    (output / RECORD_NAME).write_bytes(b'{"name": "x"\n[]\n\xff\n{"name": 1}\n')

    assert sorted(written(run(tmp_path, "google_chat", green)).values()) == ["G", "R"]
    assert len(written(run(tmp_path, "google_chat", red, green))) == 2


def live_photo(tmp_path, folder, color, video):
    """A still and its video, as Google Photos metadata."""
    still = make_picture(tmp_path / folder / "IMG_1.jpg", color)
    movie = tmp_path / folder / "IMG_1.mov"
    movie.write_bytes(b"\0\0\0\x14ftypqt  \0\0\0\0qt  " + video)
    return still, movie


@pytest.mark.parametrize("name", ["google_photos", "imessage"])
def test_live_photo_keeps_one_name(tmp_path, name):
    from common.dedup.hashing import compute_content_hash

    def process(still, movie):
        files = [still, movie]
        hashes = {p.name: compute_content_hash(p) for p in files}
        if name == "google_photos":
            content = {
                "media_files": [
                    {
                        "filename": p.name,
                        "source_path": str(p),
                        "content_hash": hashes[p.name],
                        "capture_timestamp": DATE,
                        "albums": [],
                    }
                    for p in files
                ]
            }
            info = LISTS[name][1]
        else:
            message = {
                "sender": "Alex",
                "timestamp": DATE,
                "created": DATE,
                "primary_created": DATE,
                "content": "",
                "live_photo_pair_keys": ["k"],
            }
            content = {
                "conversations": {
                    "1": {
                        "messages": [
                            {
                                **message,
                                "media_files": [p.name],
                                "source_paths": {p.name: str(p)},
                                "is_live_photo_video": p == movie,
                            }
                            for p in files
                        ]
                    }
                }
            }
            info = CHATS[name][1]
        working = tmp_path / f"working{len(list(tmp_path.glob('working*')))}"
        working.mkdir()
        (working / "metadata.json").write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "export_info": {
                        **info,
                        "export_path": str(tmp_path),
                        "export_username": "alex",
                        "processed_date": "2021-04-01",
                    },
                    "file_hashes": hashes,
                    **content,
                }
            )
        )
        module = google_photos if name == "google_photos" else imessage
        inputs = working if name == "google_photos" else [working]
        assert module.process_logic(inputs, tmp_path / "output", threads=1)
        # Damaged videos end up in issues/, with the same name
        return {p.name for p in (tmp_path / "output").rglob("*.[jm]*[gv]")}

    first = live_photo(tmp_path, "a", RED, b"one")
    names = process(*first)
    assert len(names) == 2 and len({Path(n).stem for n in names}) == 1
    assert process(*first) >= names

    more = process(*live_photo(tmp_path, "b", GREEN, b"two")) - names
    new_stills = {Path(n).stem for n in more if n.endswith(".jpg")}
    assert len(new_stills) == 1
    assert new_stills <= {Path(n).stem for n in more if n.endswith(".mov")}
