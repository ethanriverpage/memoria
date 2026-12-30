"""Finding extra copies in a fake Immich, and moving them to its trash."""

import shutil

import pytest

from common.runs.copies import clean_up_copies
from common.upload.immich import upload as immich_upload
from common.upload.new_files import NewFileUploader
from tests.helpers.fake_immich import KEY, FakeImmich
from tests.helpers.media import copy_with_details, picture, video, write_tags

pytestmark = pytest.mark.skipif(
    not shutil.which("exiftool") or not shutil.which("ffmpeg"),
    reason="needs exiftool and ffmpeg",
)

OLD, NEW = "2021:07:25 12:30:41", "2021:07:25 12:30:00"


class ListEvents:
    enabled = True

    def __init__(self):
        self.events = []

    def emit(self, type, **fields):
        self.events.append({"type": type, **fields})


@pytest.fixture
def immich(tmp_path, monkeypatch):
    with FakeImmich(tmp_path) as server:
        server.reads_details = True
        for name, value in server.environment().items():
            monkeypatch.setenv(name, value)
        yield server


def describe(path, text, taken):
    write_tags(path, f"-ImageDescription={text}", f"-DateTimeOriginal={taken}")
    return path


@pytest.fixture
def exports(tmp_path):
    """The same photo in two exports: saved again, and without the seconds."""
    old = picture(tmp_path / "out/2021/old.jpg", 1)
    new = picture(tmp_path / "out/2022/new.jpg", 1, progressive=True)
    describe(old, "Source: Instagram/x/posts\n  - One", OLD)
    describe(new, "Source: Instagram/x/posts\n  - Two", NEW)
    picture(tmp_path / "out/2022/single.jpg", 2)
    return tmp_path / "out"


def send(immich, folder, album):
    """Upload everything, as before copies were recognized."""
    immich_upload(path=str(folder), album=album, url=immich.url, key=KEY)


@pytest.fixture
def clean(immich, exports):
    def clean(expected=None):
        events = ListEvents()
        result = clean_up_copies(exports, immich.url, KEY, 2, events, expected)
        clean.found = events.events[-1] if events.events else {}
        return result

    return clean


@pytest.fixture
def uploaded(immich, exports):
    send(immich, exports / "2021", "A/a")
    send(immich, exports / "2022", "B/b")
    assert len(immich.assets) == 3


def trashed(immich):
    return sorted(a["name"] for a in immich.assets.values() if a["isTrashed"])


def test_preview_changes_nothing(immich, clean, uploaded):
    before = len(immich.writes())
    result = clean()
    assert (result.succeeded, result.ok) == (1, True)
    assert clean.found["extra"] == 1 and clean.found["in_immich"] == 3
    assert clean.found["moved"] == 0 and not any(clean.found["left"].values())
    assert len(immich.writes()) == before


def test_moves_the_less_exact_copy(immich, clean, uploaded):
    tag = immich.tags["t"] = {"name": "Mine", "color": "", "assets": set()}
    old, new = immich.find("old.jpg"), immich.find("new.jpg")
    new["tags"] = [{"id": "t"}]
    result = clean(1)
    assert (result.succeeded, result.failed, clean.found["moved"]) == (1, 0, 1)
    assert trashed(immich) == ["new.jpg"]
    # What stays has everything that the copy had
    assert old["id"] in immich.album("A/a") & immich.album("B/b") & tag["assets"]
    text = "Source: Instagram/x/posts\n  - One\n  - Two"
    assert old["exifInfo"]["description"] == text
    assert old["localDateTime"].startswith("2021-07-25T12:30:41")
    assert clean().succeeded == 0


@pytest.mark.parametrize("number", [2, 5])
def test_moves_nothing_if_the_number_changed(immich, clean, uploaded, number):
    before = len(immich.writes())
    assert clean(number).reason == "copies_changed"
    assert len(immich.writes()) == before and trashed(immich) == []


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"isFavorite": True, "localDateTime": None}, "not_ready"),
        ({"visibility": "archive"}, "marked"),
        ({"stack": {"id": "s"}}, "marked"),
        ({"livePhotoVideoId": "v"}, "live_photo"),
        ({"localDateTime": "2021-07-25T12:31:00.000Z"}, "other_time"),
        ({"exifInfo.orientation": 6}, "other_details"),
        ({"exifInfo.description": "Our holiday"}, "other_details"),
        ({"exifInfo.exifImageWidth": None}, "not_ready"),
    ],
)
def test_copies_that_stay(immich, clean, uploaded, change, reason):
    asset = immich.find("new.jpg")
    for name, value in change.items():
        group, _, key = name.rpartition(".")
        (asset[group] if group else asset)[key] = value
    assert clean().succeeded == 0
    assert clean.found["left"][reason] == 1


def test_favorites_and_places_are_kept(immich, clean, uploaded):
    immich.find("new.jpg")["isFavorite"] = True
    assert clean(1).succeeded == 1
    assert trashed(immich) == ["old.jpg"]
    # The seconds of the other copy aren't lost
    kept = immich.find("new.jpg")
    assert kept["exifInfo"]["dateTimeOriginal"] == "2021-07-25T12:30:41+00:00"


def test_colors_of_another_profile(immich, clean, exports):
    from PIL import ImageCms

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    path = picture(exports / "2022/new.jpg", 1, progressive=True, icc_profile=profile)
    describe(path, "Source: Instagram/x/posts", NEW)
    send(immich, exports, "A/a")
    assert clean().succeeded == 0 and clean.found["left"]["other_details"] == 1


def test_videos(immich, clean, exports):
    first = video(exports / "2021/a.mp4", 3)
    second = copy_with_details(
        first, exports / "2022/b.mp4", "Source: Instagram/x/posts"
    )
    write_tags(second, "-CreateDate=2024:01:02 03:04:00")
    write_tags(first, "-CreateDate=2024:01:02 03:04:09")
    send(immich, exports, "A/a")
    assert clean(2).succeeded == 2
    assert trashed(immich) == ["b.mp4", "new.jpg"]


@pytest.mark.parametrize("asked", ["PUT /assets", "PUT /albums", "GET /albums?"])
def test_copy_stays_if_something_fails(immich, clean, uploaded, asked):
    method, start = asked.split()
    immich.fail = lambda m, p: 500 if m == method and p.startswith(start) else None
    result = clean(1)
    assert (result.succeeded, result.failed, result.ok) == (0, 1, False)
    assert trashed(immich) == []


def test_never_without_a_trash(immich, clean, uploaded):
    immich.trash = False
    assert clean(1).reason == "trash_off"
    assert trashed(immich) == [] and immich.count("DELETE", "/assets") == 0


def test_refused_key(immich, clean, uploaded):
    immich.fail = lambda method, path: 403
    assert clean().reason == "immich_auth_failed"


class TestUpload:
    @pytest.fixture
    def upload(self, immich):
        def upload(folder, album):
            return NewFileUploader(immich.url, KEY, 2).upload(
                sorted(p for p in folder.rglob("*.*")),
                folder,
                album,
                immich_upload,
                lambda: None,
                url=immich.url,
                key=KEY,
            )

        return upload

    @pytest.mark.parametrize("order", [("2021", "2022"), ("2022", "2021")])
    def test_photo_that_was_saved_again(self, immich, exports, upload, order):
        assert upload(exports / order[0], "A/a").returncode == 0
        outcome = upload(exports / order[1], "B/b")
        assert (outcome.returncode, outcome.counts.already_uploaded) == (0, 1)
        assert len(immich.assets) == 2 and outcome.details_failed == 0
        (shared,) = immich.album("A/a") & immich.album("B/b")
        shared = immich.assets[shared]
        assert shared["localDateTime"].startswith("2021-07-25T12:30:41")
        lines = shared["exifInfo"]["description"].splitlines()
        assert sorted(lines[1:]) == ["  - One", "  - Two"]
        # Nothing changes again
        before = immich.count("PUT", f"/assets/{shared['id']}")
        upload(exports / order[0], "A/a")
        assert immich.count("PUT", f"/assets/{shared['id']}") == before

    def test_both_in_one_upload(self, immich, exports, upload):
        outcome = upload(exports, "A/a")
        assert (outcome.counts.new, outcome.counts.already_uploaded) == (2, 1)
        text = immich.find("old.jpg")["exifInfo"]["description"]
        assert text.endswith("- One\n  - Two")

    def test_details_are_not_worth_a_failure(self, immich, exports, upload):
        upload(exports / "2021", "A/a")
        immich.fail = lambda m, p: 403 if (m, p[:8]) == ("PUT", "/assets/") else None
        outcome = upload(exports / "2022", "B/b")
        assert (outcome.returncode, outcome.details_failed) == (0, 1)

    def test_waits_until_immich_read_the_file(
        self, immich, exports, upload, monkeypatch
    ):
        upload(exports / "2021", "A/a")
        exif = immich.find("old.jpg")["exifInfo"]
        exif["exifImageWidth"] = None
        monkeypatch.setattr("common.upload.new_files._DETAILS_TIMEOUT", 0)
        assert upload(exports / "2022", "B/b").details_failed == 1
        assert exif["description"].endswith("One")
        exif["exifImageWidth"] = 48
        assert upload(exports / "2022", "B/b").details_failed == 0
        assert exif["description"].endswith("Two")
