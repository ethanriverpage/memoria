"""The site shows what memoria made of photos and videos, if that is there."""

import io
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest
import xxhash
from fastapi.testclient import TestClient
from PIL import Image

import viewer.db.connection as connection
from common.files.written import RECORD_NAME
from viewer import playable
from viewer.api.server import app
from viewer.db import close_pool, get_connection, get_transaction, init_database, init_pool
from viewer.pipeline.reimport import ReimportHandler
from viewer.processed import link_output, read_output

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


@pytest.fixture
def data(tmp_path, monkeypatch):
    close_pool()
    monkeypatch.setattr(connection, "_DATABASE_PATH", None)
    folder = tmp_path / "data"
    folder.mkdir()
    init_database(folder / "messages.db")
    init_pool(max_size=4)
    yield folder
    close_pool()


@pytest.fixture
def client(data):
    return TestClient(app)


@pytest.fixture
def original(tmp_path):
    path = tmp_path / "export/IMG_1.png"
    path.parent.mkdir()
    picture(path, RED)
    return path


def picture(path, color):
    Image.new("RGB", (32, 32), color).save(path)


def checksum(path):
    return xxhash.xxh64(path.read_bytes()).hexdigest()


def add_message(id, path, platform="snapchat", type="image/png", hash=None):
    """Add a message with an attachment. Both have the same ID."""
    with get_transaction() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO conversations (id, platform, platform_id)"
            " VALUES (?, ?, 'chat')",
            (platform, platform),
        )
        conn.execute(
            "INSERT INTO messages (id, conversation_id, platform, timestamp,"
            " is_from_me, message_type)"
            " VALUES (?, ?, ?, '2024-01-01T00:00:00+00:00', TRUE, 'media')",
            (id, platform, platform),
        )
        conn.execute(
            "INSERT INTO attachments (id, message_id, source_path, original_filename,"
            " mime_type, checksum) VALUES (?, ?, ?, ?, ?, ?)",
            (id, id, str(path), path.name, type, hash or checksum(path)),
        )


def add_processed(output, name, source, color=None, folder="Snapchat/alex/messages"):
    """Add a file to an output, with the record that processing makes."""
    path = output / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if color:
        picture(path, color)
    with (path.parent / RECORD_NAME).open("a") as record:
        record.write(json.dumps({"name": name, "source": source}) + "\n")
    return path


def color_of(response):
    assert response.status_code == 200, response.text
    with Image.open(io.BytesIO(response.content)) as image:
        pixel = image.convert("RGB").getpixel((16, 16))
    return tuple(255 if value > 127 else 0 for value in pixel)


def urls(client, id):
    """Return the URLs of an attachment. Both lists have the same."""
    [item] = [
        i for i in client.get("/api/media/gallery").json()["items"] if i["id"] == id
    ]
    [attachment] = client.get(f"/api/messages/{id}").json()["attachments"]
    assert attachment["url"] == item["media_url"]
    assert attachment["thumbnail_url"] == item["thumbnail_url"]
    return SimpleNamespace(full=item["media_url"], thumbnail=item["thumbnail_url"])


class TestWhichFile:
    def test_processed_instead_of_the_original(self, client, original, tmp_path):
        out = tmp_path / "out"
        made = add_processed(out, "snap-1.png", checksum(original), BLUE)
        # It doesn't matter which one is first
        add_message("a", original)
        link_output(out)
        add_message("b", original)
        for id in "ab":
            response = client.get(urls(client, id).full)
            assert color_of(response) == BLUE
            assert 'filename="IMG_1.png"' in response.headers["content-disposition"]

        made.unlink()
        assert color_of(client.get(urls(client, "a").full)) == RED

    def test_original_is_gone(self, client, original, tmp_path):
        add_processed(tmp_path / "out", "snap-1.png", checksum(original), BLUE)
        add_message("a", original)
        link_output(tmp_path / "out")
        original.unlink()
        assert color_of(client.get(urls(client, "a").full)) == BLUE
        assert color_of(client.get(urls(client, "a").thumbnail)) == BLUE

    def test_nothing_was_processed(self, client, original):
        add_message("a", original)
        assert urls(client, "a").full == "/api/media/attachments/a"
        assert color_of(client.get(urls(client, "a").full)) == RED

    def test_other_extension(self, client, original, tmp_path):
        # Processing gives files the extension of what they really are
        key = checksum(original)
        add_processed(tmp_path / "out", "snap-1.jpg", key, BLUE)
        add_message("a", original)
        link_output(tmp_path / "out")
        response = client.get(urls(client, "a").full)
        assert response.headers["content-type"] == "image/jpeg"
        assert 'filename="IMG_1.jpg"' in response.headers["content-disposition"]

    def test_newest_output(self, client, original, tmp_path):
        key = checksum(original)
        add_processed(tmp_path / "1", "a.png", key, BLUE)
        add_processed(tmp_path / "2", "a.png", key, GREEN)
        add_message("a", original)
        for name in "12":
            link_output(tmp_path / name)
        assert color_of(client.get(urls(client, "a").full)) == GREEN
        shutil.rmtree(tmp_path / "2")
        assert color_of(client.get(urls(client, "a").full)) == BLUE

    def test_written_for_another_platform(self, client, original, tmp_path):
        """Without duplicates, a photo is only written for one of its platforms."""
        key = checksum(original)
        folder = "Google/alex/photos"
        add_processed(tmp_path / "out", "g.png", key, BLUE, folder)
        # But an overlay belongs to a snap
        add_processed(tmp_path / "out", "s.png", f"{key}+0123", GREEN)
        link_output(tmp_path / "out")
        add_message("a", original, "imessage")
        add_message("b", original, "snapchat")
        assert color_of(client.get(urls(client, "a").full)) == BLUE
        assert color_of(client.get(urls(client, "b").full)) == GREEN


class TestOverlays:
    def test_url_and_thumbnail_change(self, client, original, tmp_path):
        """Browsers keep thumbnails for a year, so a new one needs another URL."""
        out, key = tmp_path / "out", checksum(original)
        plain = add_processed(out, "1.png", key, RED)
        add_message("a", original)
        link_output(out)
        before = urls(client, "a")
        assert color_of(client.get(before.thumbnail)) == RED

        # As after matching an overlay on the page
        plain.unlink()
        add_processed(out, "2.png", f"{key}+0123456789abcdef", BLUE)
        link_output(out)
        after = urls(client, "a")
        assert after.full == "/api/media/attachments/a?overlay=0123456789abcdef"
        assert after.thumbnail != before.thumbnail
        assert color_of(client.get(after.thumbnail)) == BLUE
        assert color_of(client.get(after.full)) == BLUE

    def test_linking_again_keeps_thumbnails(self, client, original, tmp_path):
        add_processed(tmp_path / "out", "1.png", f"{checksum(original)}+01", BLUE)
        add_message("a", original)
        link_output(tmp_path / "out")
        client.get(urls(client, "a").thumbnail)
        link_output(tmp_path / "out")
        with get_connection() as conn:
            [row] = conn.execute("SELECT thumbnail_data FROM attachments").fetchall()
        assert row["thumbnail_data"]

    @pytest.mark.parametrize("other", ["+02", ""])
    def test_unclear_which_message_had_it(self, client, original, tmp_path, other):
        key = checksum(original)
        add_processed(tmp_path / "out", "1.png", f"{key}+01", BLUE)
        color = GREEN if other else RED
        add_processed(tmp_path / "out", "2.png", key + other, color)
        add_message("a", original)
        link_output(tmp_path / "out")
        assert urls(client, "a").full == "/api/media/attachments/a"
        assert color_of(client.get(urls(client, "a").full)) == RED

    def test_matched_in_an_older_output(self, client, original, tmp_path):
        key = checksum(original)
        add_processed(tmp_path / "1", "1.png", f"{key}+01", BLUE)
        add_processed(tmp_path / "2", "1.png", key, RED)
        add_message("a", original)
        for name in "12":
            link_output(tmp_path / name)
        assert color_of(client.get(urls(client, "a").full)) == BLUE


class TestLinks:
    def test_what_is_left_out(self, tmp_path):
        out = tmp_path / "out"
        kept = add_processed(out, "1.png", "aa", RED, "Instagram/x/public-media/posts")
        add_processed(out, "gone.png", "bb")
        add_processed(out, "2.png", "", RED)  # Its original couldn't be read
        add_processed(out, "3.png", "cc", RED, "Google/x/chat/issues/failed-processing")
        [found] = read_output(out)
        assert (found.path, found.platform) == (str(kept), "instagram_media")

    def test_survive_a_new_import(self, client, original, tmp_path):
        add_processed(tmp_path / "out", "1.png", checksum(original), BLUE)
        link_output(tmp_path / "out")
        add_message("a", original)
        ReimportHandler().full_clear()
        add_message("b", original)
        assert color_of(client.get(urls(client, "b").full)) == BLUE

    def test_drive_is_not_connected(self, data, tmp_path):
        out = tmp_path / "drive/out"
        add_processed(out, "1.png", "aa", BLUE)
        link_output(out)

        def count():
            with get_connection() as conn:
                return conn.execute("SELECT COUNT(*) FROM processed_files").fetchone()[0]

        (tmp_path / "drive").rename(tmp_path / "away")
        link_output(out)
        assert count() == 1
        (tmp_path / "away").rename(tmp_path / "drive")
        shutil.rmtree(out)  # Deleted
        link_output(out)
        assert count() == 0


@needs_ffmpeg
class TestVideos:
    @pytest.fixture
    def video(self, client, tmp_path):
        """A snap like those of memoria: blue with overlay, and the red original."""
        path = tmp_path / "export/snap.mp4"
        path.parent.mkdir()
        colors = ["-f", "lavfi", "-i", "color=red:s=64x64:d=2:r=10"]
        run = ["ffmpeg", "-v", "error", *colors]
        subprocess.run([*run, "-pix_fmt", "yuv420p", str(path)], check=True)
        source = f"{checksum(path)}+0123"
        made = add_processed(tmp_path / "out", "snap-1.mkv", source)
        command = [*run, "-f", "lavfi", "-i", "color=blue:s=33x33:d=2:r=10"]
        command += ["-f", "lavfi", "-i", "sine=d=2", "-map", "1:v", "-map", "0:v"]
        # The original is larger, which ffmpeg would prefer
        command += ["-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv444p", str(made)]
        subprocess.run(command, check=True)
        link_output(tmp_path / "out")
        add_message("v", path, type="video/mp4")
        return made

    def probe(self, content, tmp_path):
        path = tmp_path / "answer.mp4"
        path.write_bytes(content)
        entries = "stream=codec_name,pix_fmt,width:format=format_name"
        command = ["ffprobe", "-v", "error", "-of", "json", "-show_entries", entries]
        out = subprocess.run([*command, str(path)], capture_output=True, check=True)
        frame = ["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1"]
        frame += ["-f", "image2pipe", "-c:v", "png", "-"]
        image = subprocess.run(frame, capture_output=True, check=True).stdout
        with Image.open(io.BytesIO(image)) as opened:
            pixel = opened.convert("RGB").getpixel((16, 16))
        return json.loads(out.stdout), tuple(255 if v > 127 else 0 for v in pixel)

    def test_playable(self, client, video, data, tmp_path):
        url = urls(client, "v").full
        response = client.get(url)
        assert response.headers["content-type"] == "video/mp4"
        assert 'filename="snap.mp4"' in response.headers["content-disposition"]
        found, color = self.probe(response.content, tmp_path)
        assert color == BLUE
        streams = found["streams"]
        assert [s["codec_name"] for s in streams] == ["h264", "aac"]
        assert (streams[0]["pix_fmt"], streams[0]["width"]) == ("yuv420p", 32)
        assert color_of(client.get(urls(client, "v").thumbnail)) == BLUE

        # Safari only plays videos that it can ask for in parts
        part = client.get(url, headers={"Range": "bytes=0-99"})
        assert (part.status_code, len(part.content)) == (206, 100)
        folder = data / "playable"
        [made] = folder.iterdir()
        assert made.stat().st_mode & 0o777 == 0o600
        assert folder.stat().st_mode & 0o777 == 0o700

    def test_converted_once(self, client, video, monkeypatch):
        url = urls(client, "v").full
        first = client.get(url).content
        monkeypatch.setattr(playable, "_convert", None)
        assert client.get(url).content == first

    def test_original_if_that_fails(self, client, video, tmp_path):
        video.write_bytes(b"damaged")
        response = client.get(urls(client, "v").full)
        assert self.probe(response.content, tmp_path)[1] == RED
        assert color_of(client.get(urls(client, "v").thumbnail)) == RED

    def test_old_videos_are_deleted(self, client, video, data, monkeypatch):
        old = data / "playable/old.mp4"
        old.parent.mkdir()
        old.write_bytes(b"x")
        monkeypatch.setattr(playable, "_MAX_BYTES", 1)
        assert client.get(urls(client, "v").full).status_code == 200
        assert not old.exists()
        assert len(list(old.parent.iterdir())) == 1

    def test_deleted_with_all_data(self, client, video, data):
        client.get(urls(client, "v").full)
        assert client.post("/api/import/clear", json={}).status_code == 200
        assert not (data / "playable").exists()
        assert video.is_file()
