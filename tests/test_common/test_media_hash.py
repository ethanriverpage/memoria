"""The media hash: the same for copies with other details, different for all else."""

import json
import shutil
import subprocess

import pytest
from PIL import Image

from common.files.written import RECORD_NAME
from common.upload import media_hash
from common.upload.media_hash import read_media
from tests.helpers.media import animation, copy_with_details, picture, video

pytestmark = pytest.mark.skipif(
    not shutil.which("exiftool") or not shutil.which("ffmpeg"),
    reason="needs exiftool and ffmpeg",
)


def hashes(*paths):
    found = read_media(paths, show_progress=False)
    return [found[path].hash for path in paths]


@pytest.mark.parametrize("name", ["a.jpg", "a.png", "a.webp", "a.tiff", "a.gif", "a.mp4", "a.mov"])
def test_details_do_not_count(tmp_path, name):
    make = {"gif": animation, "mp4": video, "mov": video}.get(name[2:], picture)
    first = make(tmp_path / name, 1)
    copy = copy_with_details(first, tmp_path / f"copy/another-{name}")
    other = make(tmp_path / f"other/{name}", 2)
    a, b, c = hashes(first, copy, other)
    assert a == b != c
    assert None not in (a, c)


def test_heic(tmp_path):
    pillow_heif = pytest.importorskip("pillow_heif")
    pillow_heif.register_heif_opener()
    first = picture(tmp_path / "a.heic", 1)
    copy = copy_with_details(first, tmp_path / "b.heic")
    motion = tmp_path / "c.heic"
    motion.write_bytes(first.read_bytes() + b"\0\0\0\x0cmpvdFILM")
    a, b, c = hashes(first, copy, motion)
    assert a == b != c


def test_plain_pictures_of_different_shapes(tmp_path):
    """ImageDataHash alone is the same for each of these pairs."""
    pairs = []
    for suffix in ("jpg", "tiff"):
        paths = [tmp_path / f"{size[0]}.{suffix}" for size in ((64, 128), (128, 64))]
        for path, size in zip(paths, ((64, 128), (128, 64))):
            Image.new("RGB", size, (9, 9, 9)).save(path)
        pairs.append(paths)
    for suffix in ("png", "tiff"):
        paths = [tmp_path / f"palette{i}.{suffix}" for i in range(2)]
        for path, colors in zip(paths, ([255, 0, 0, 0, 0, 255], [0, 255, 0, 9, 9, 0])):
            image = Image.new("P", (32, 32))
            image.putpalette(colors + [0] * 762)
            image.putdata([i % 2 for i in range(1024)])
            image.save(path)
        pairs.append(paths)
    for first, second in pairs:
        command = ["exiftool", "-api", "ImageHashType=SHA256", "-s3", "-ImageDataHash"]
        done = subprocess.run([*command, first, second], capture_output=True, text=True)
        lines = [line for line in done.stdout.splitlines() if len(line) == 64]
        assert len(lines) == 2 and lines[0] == lines[1], "the test proves nothing"
        a, b = hashes(first, second)
        assert a and b and a != b


def test_other_quantization_tables(tmp_path):
    first = picture(tmp_path / "a.jpg", 1, quality=50)
    data = bytearray(first.read_bytes())
    data[data.index(b"\xff\xdb") + 5] ^= 1
    second = tmp_path / "b.jpg"
    second.write_bytes(data)
    a, b = hashes(first, second)
    assert a != b


def test_progressive_jpeg(tmp_path):
    first = picture(tmp_path / "a.jpg", 1, (300, 200), progressive=True)
    a, b = hashes(first, copy_with_details(first, tmp_path / "b.jpg"))
    assert a == b


def test_motion_photo_is_not_the_photo_alone(tmp_path):
    photo = picture(tmp_path / "a.jpg", 1)
    motion = tmp_path / "b.jpg"
    motion.write_bytes(photo.read_bytes() + b"\0\0\0\x18ftypmp42" + b"film" * 50)
    copy = copy_with_details(motion, tmp_path / "c.jpg")
    a, b, c = hashes(photo, motion, copy)
    assert a != b == c


def test_animations(tmp_path):
    first = animation(tmp_path / "a.gif", 1, 2)
    same_start = animation(tmp_path / "b.gif", 1, 3)
    slower = animation(tmp_path / "c.gif", 1, 2, duration=500)
    assert len({*hashes(first, same_start, slower)}) == 3


def test_files_without_a_hash_from_exiftool(tmp_path):
    """The whole file counts then, and never the hash of no data."""
    first = picture(tmp_path / "a.bmp", 1)
    copy = tmp_path / "copy.bmp"
    shutil.copyfile(first, copy)
    broken = [tmp_path / name for name in ("a.jpg", "b.jpg", "a.gif")]
    for path in broken:
        path.write_bytes(b"GIF89a broken" if path.suffix == ".gif" else path.name.encode())
    a, b, *rest = hashes(first, copy, *broken)
    assert a == b
    assert None not in rest and len({a, *rest}) == 4


def test_empty_and_missing_files(tmp_path):
    empty = tmp_path / "a.jpg"
    empty.touch()
    assert hashes(empty, tmp_path / "b.jpg") == [None, None]


def test_hash_of_no_data_is_no_hash(tmp_path, monkeypatch):
    paths = [picture(tmp_path / f"{i}.jpg", i) for i in range(2)]
    monkeypatch.setattr(
        media_hash,
        "_run_exiftool",
        lambda files: {str(p): {"File:ImageDataHash": media_hash._NO_DATA} for p in files},
    )
    a, b = hashes(*paths)
    assert a and b and a != b


@pytest.mark.parametrize("problem", ["missing", "old"])
def test_without_a_usable_exiftool(tmp_path, monkeypatch, problem):
    """A hash of the whole file would hide that copies can't be recognized."""

    def run(files):
        if problem == "missing":
            raise FileNotFoundError("exiftool")
        return {str(p): {"File:ImageWidth": 48} for p in files}

    monkeypatch.setattr(media_hash, "_run_exiftool", run)
    monkeypatch.setattr(media_hash, "_can_hash", False)
    photo, gif, bmp = hashes(
        picture(tmp_path / "a.jpg", 1),
        animation(tmp_path / "a.gif", 1, 2),
        picture(tmp_path / "a.bmp", 1),
    )
    assert photo is None and gif and bmp


def test_unusual_names(tmp_path):
    names = ["-b.jpg", "#c.jpg", "\u00e4 \u732b.jpg", " d .jpg", "e\nf.jpg", "[g]*.jpg"]
    paths = [picture(tmp_path / name, i) for i, name in enumerate(names)]
    found = dict(zip(names, hashes(*paths)))
    assert found.pop("e\nf.jpg") is None  # Uploaded, but not recognized
    assert None not in found.values() and len(set(found.values())) == 5


def test_content_id_of_live_photos(tmp_path):
    photo = picture(tmp_path / "a.jpg", 1, content_id="A" * 36)
    film = video(tmp_path / "a.mov", 1, content_id="A" * 36)
    found = read_media([photo, film], show_progress=False)
    assert {media.content_id for media in found.values()} == {"A" * 36}


def live_photo_video(path, seed):
    """A video with a track of 1/600 s, as iPhones add to mark the still picture."""
    film = video(path.with_name(f"film-{path.name}"), seed)
    still = path.with_name(f"still-{path.name}")
    source = ["-f", "lavfi", "-i", "color=s=16x16:r=600", "-frames:v", "1"]
    source += ["-c:v", "mjpeg", "-video_track_timescale", "600", still]
    both = ["-i", film, "-i", still, "-map", "0", "-map", "1", "-c", "copy", path]
    for arguments in (source, both):
        subprocess.run(["ffmpeg", "-v", "error", *arguments], check=True)
    return path


def test_videos_of_live_photos(tmp_path):
    first = live_photo_video(tmp_path / "a.mov", 1)
    tags = media_hash._run_exiftool([first])[str(first)]
    durations = [tags[f"Track{number}:MediaDuration"] for number in (1, 2)]
    assert durations == [0.4, "0.00166666666666667"], "the test proves nothing"
    copy = copy_with_details(first, tmp_path / "copy.mov")
    other = live_photo_video(tmp_path / "other/a.mov", 2)
    a, b, c = hashes(first, copy, other)
    assert a == b != c
    assert None not in (a, c)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(2, "2"), (2.04, "2.0"), ("0.00166666666666667", "0.0"), ("undef", '"undef"')],
)
def test_lengths(value, expected):
    """As JSON, which is what is hashed. 2 and 2.0 are different there."""
    assert json.dumps(media_hash._round(value)) == expected


def test_unknown_mkv_is_compared_as_a_file(tmp_path):
    """Without a record of an overlay, only the same file is the same media."""
    first, second = video(tmp_path / "a.mkv", 1), video(tmp_path / "b.mkv", 2)
    copy = tmp_path / "c.mkv"
    shutil.copy(first, copy)
    lines = [{"name": p.name, "source": "0123456789abcdef"} for p in (first, second)]
    (tmp_path / RECORD_NAME).write_text("\n".join(map(json.dumps, lines)))
    a, b, c = hashes(first, second, copy)
    assert a == c != b
    assert None not in (a, b)
