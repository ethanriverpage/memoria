"""Photos that were saved again: recognized by their pixels, and nothing else."""

import shutil

import pytest
from PIL import Image

from common.upload.media_hash import read_media
from common.upload.memory import UploadMemory
from common.upload.pictures import find_pictures, hash_picture
from tests.helpers.media import animation, copy_with_details, picture

pytestmark = pytest.mark.skipif(not shutil.which("exiftool"), reason="needs exiftool")


def test_same_pixels_in_another_jpeg_format(tmp_path):
    first = picture(tmp_path / "a.jpg", 1)
    second = picture(tmp_path / "b.jpg", 1, progressive=True)
    media = read_media([first, second], show_progress=False)
    assert media[first].hash != media[second].hash
    assert hash_picture(first) == hash_picture(second) is not None
    assert hash_picture(copy_with_details(first, tmp_path / "c.jpg")) == hash_picture(
        first
    )


def test_similar_is_not_the_same(tmp_path):
    first = picture(tmp_path / "a.png", 1)
    image = Image.open(first)
    red, green, blue = image.getpixel((5, 5))
    image.putpixel((5, 5), (red, green, blue ^ 1))
    image.save(tmp_path / "b.png")
    Image.open(first).save(tmp_path / "c.jpg", quality=95)
    Image.open(first).resize((96, 64)).save(tmp_path / "d.png")
    found = {hash_picture(p) for p in tmp_path.iterdir()}
    assert len(found) == 4 and None not in found


def test_shapes_and_transparency_count(tmp_path):
    for name, size, mode, color in (
        ("a", (64, 32), "RGB", (9, 9, 9)),
        ("b", (32, 64), "RGB", (9, 9, 9)),
        ("c", (64, 32), "RGBA", (9, 9, 9, 100)),
    ):
        Image.new(mode, size, color).save(tmp_path / f"{name}.png")
    assert len({hash_picture(p) for p in tmp_path.iterdir()}) == 3
    # The same colors, stored in another way
    Image.new("RGBA", (64, 32), (9, 9, 9, 255)).save(tmp_path / "d.png")
    Image.new("L", (64, 32), 9).save(tmp_path / "e.png")
    assert (
        hash_picture(tmp_path / "a.png")
        == hash_picture(tmp_path / "d.png")
        == hash_picture(tmp_path / "e.png")
    )


def test_what_follows_the_picture_counts(tmp_path):
    first = picture(tmp_path / "a.jpg", 1)
    motion = tmp_path / "b.jpg"
    motion.write_bytes(first.read_bytes() + b"a film")
    assert hash_picture(first) != hash_picture(motion)


def test_no_hash_if_it_can_not_be_exact(tmp_path):
    cut = picture(tmp_path / "cut.jpg", 1, size=(200, 200))
    cut.write_bytes(cut.read_bytes()[:3000])
    (tmp_path / "text.jpg").write_text("not a picture")
    Image.new("I;16", (8, 8), 300).save(tmp_path / "deep.png")
    frames = [Image.new("RGB", (8, 8), (i, 0, 0)) for i in (1, 200)]
    frames[0].save(tmp_path / "moves.webp", save_all=True, append_images=frames[1:])
    animation(tmp_path / "a.gif", 1, 2)
    assert {hash_picture(p) for p in tmp_path.iterdir()} == {None}


def test_every_picture_is_decoded_once(tmp_path, monkeypatch):
    paths = [picture(tmp_path / f"{i}.jpg", i) for i in range(3)]
    paths.append(copy_with_details(paths[0], tmp_path / "copy.jpg"))
    media = read_media(paths, show_progress=False)
    memory = UploadMemory(tmp_path / "uploads.db", "http://a", "user")
    # Without storing, as for a memory that is only read
    assert len(find_pictures(memory, media, 2, store=False)) == 3
    assert memory.find_pictures(m.hash for m in media.values()) == {}
    first = find_pictures(memory, media, 2)
    monkeypatch.setattr("common.upload.pictures.hash_picture", None)
    assert find_pictures(memory, media, 2) == first


def test_older_list_of_uploads_can_be_read(tmp_path):
    path = tmp_path / "uploads.db"
    memory = UploadMemory(path, "http://a", "user")
    memory._db.execute("DROP TABLE pictures")
    memory.close()
    memory = UploadMemory.open_read_only(path, "http://a", "user")
    assert memory.find_pictures(["m1"]) == {}
    assert memory.find(["m1"], {"m1": "p1"}) == {}


def test_live_photos_are_left_alone(tmp_path):
    photo = picture(
        tmp_path / "a.jpg", 1, content_id="0F1E2D3C-0000-4000-8000-ABCDEF012345"
    )
    media = read_media([photo], show_progress=False)
    memory = UploadMemory(tmp_path / "uploads.db", "http://a", "user")
    assert find_pictures(memory, media, 1) == {}
