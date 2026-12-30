"""Uploads and the cleanup of copies, after contact names were written into captions."""

import shutil

import pytest

from common.runs.copies import clean_up_copies
from common.runs.events import NullEvents
from common.upload.caption_store import Saved
from common.upload.immich import upload as immich_upload
from common.upload.new_files import NewFileUploader
from tests.helpers.fake_immich import KEY
from tests.helpers.media import picture, write_tags
from tests.viewer.captions.test_command import (  # noqa: F401
    ORIGINAL,
    PHONE,
    caption,
    renamed,
    setup,
)

pytestmark = pytest.mark.skipif(
    not shutil.which("exiftool"), reason="needs exiftool"
)

NEW_LINE = f'\n  - {PHONE} in "Trip"'
NEW_LINE_RENAMED = '\n  - Jordan in "Trip"'


@pytest.fixture
def world(setup, tmp_path):  # noqa: F811
    setup.immich.reads_details = True
    setup.jordan = setup.contact("Jordan", ("imessage", "phone", PHONE))

    def file(name, text=ORIGINAL, **options):
        path = picture(tmp_path / f"out/{name}/{name}.jpg", 1, **options)
        write_tags(
            path, f"-ImageDescription={text}", "-DateTimeOriginal=2021:07:25 12:30:41"
        )
        return path

    def upload(path):
        outcome = NewFileUploader(setup.immich.url, KEY, 2).upload(
            [path],
            path.parent,
            "iMessage/mac",
            immich_upload,
            lambda: None,
            url=setup.immich.url,
            key=KEY,
        )
        assert outcome.returncode == 0
        return outcome

    def send_everything(path):
        """Upload a copy, as before copies were recognized."""
        immich_upload(
            path=str(path.parent), album="iMessage/mac", url=setup.immich.url, key=KEY
        )

    def clean(number):
        return clean_up_copies(
            tmp_path / "out", setup.immich.url, KEY, 2, NullEvents(), number
        )

    setup.file, setup.upload, setup.clean = file, upload, clean
    setup.send_everything = send_everything
    return setup


def test_upload_does_not_add_the_number_again(world):
    world.upload(world.file("a"))
    world.run("--apply")
    photo = world.immich.find("a.jpg")
    assert caption(photo) == renamed("Jordan")

    outcome = world.upload(world.file("b", progressive=True))
    assert (outcome.counts.already_uploaded, outcome.details_failed) == (1, 0)
    assert caption(photo) == renamed("Jordan")
    # Later changes of the contact still arrive, and it can be undone
    world.rename(world.jordan, "Jordan Blake")
    world.run("--apply")
    assert caption(photo) == renamed("Jordan Blake")
    world.run("--undo", "--apply")
    assert caption(photo) == ORIGINAL


def test_upload_adds_only_what_is_new(world, capsys):
    world.upload(world.file("a"))
    world.run("--apply")
    photo = world.immich.find("a.jpg")
    world.upload(world.file("b", ORIGINAL + NEW_LINE, progressive=True))
    assert caption(photo) == renamed("Jordan") + NEW_LINE

    world.run("--apply")
    assert caption(photo) == renamed("Jordan") + NEW_LINE_RENAMED
    assert "edited in Immich" not in capsys.readouterr().out
    world.upload(world.file("c", ORIGINAL + NEW_LINE, progressive=True))
    assert caption(photo) == renamed("Jordan") + NEW_LINE_RENAMED
    world.run("--undo", "--apply")
    assert caption(photo) == ORIGINAL + NEW_LINE


def test_details_that_failed_are_added_by_the_next_upload(world):
    world.upload(world.file("a"))
    world.run("--apply")
    photo = world.immich.find("a.jpg")
    second = world.file("b", ORIGINAL + NEW_LINE, progressive=True)
    world.immich.fail = lambda method, path: (
        500 if method == "PUT" and path.startswith("/assets/") else None
    )
    assert world.upload(second).details_failed == 1
    world.immich.fail = lambda method, path: None
    assert world.upload(second).details_failed == 0
    assert caption(photo) == renamed("Jordan") + NEW_LINE


@pytest.mark.parametrize("text", ["My own words", "", "Source: iMessage/mac\n  - Me"])
def test_upload_after_an_edit_in_immich(world, text):
    world.upload(world.file("a"))
    world.run("--apply")
    photo = world.immich.find("a.jpg")
    photo["exifInfo"]["description"] = text
    world.upload(world.file("b", progressive=True))
    assert caption(photo) == text
    world.run("--apply")
    assert caption(photo) == text


def test_old_lines_that_were_added_before_are_removed(world, capsys):
    """By an upload that didn't know the original, such as on another computer."""
    photo = world.photo(ORIGINAL)
    world.run("--apply")
    old_line = ORIGINAL.split("\n", 1)[1]
    photo["exifInfo"]["description"] += "\n" + old_line + NEW_LINE
    world.run("--apply")
    assert caption(photo) == renamed("Jordan") + NEW_LINE_RENAMED

    photo["exifInfo"]["description"] += "\n" + old_line
    world.run("--undo", "--apply")
    assert caption(photo) == ORIGINAL + NEW_LINE
    assert "edited in Immich" not in capsys.readouterr().out


@pytest.mark.parametrize("both", [True, False])
@pytest.mark.parametrize("kept", ["a.jpg", "b.jpg"])
def test_moving_copies_to_the_trash(world, kept, both):
    world.send_everything(world.file("a"))
    first = world.immich.find("a.jpg")
    if both:
        world.send_everything(world.file("b", progressive=True))
        world.run("--apply")
    else:  # The other copy still has the number
        world.run("--apply")
        world.send_everything(world.file("b", progressive=True))
    assert caption(first) == renamed("Jordan")
    world.immich.find(kept)["isFavorite"] = True

    assert world.clean(1).succeeded == 1
    photo = world.immich.find(kept)
    assert [a["name"] for a in world.immich.assets.values() if not a["isTrashed"]] == [
        kept
    ]
    assert caption(photo) in (ORIGINAL, renamed("Jordan"))
    if both or kept == "a.jpg":
        assert caption(photo) == renamed("Jordan")
    world.run("--apply")
    assert caption(photo) == renamed("Jordan")
    world.run("--undo", "--apply")
    assert caption(photo) == ORIGINAL


def test_a_message_of_the_other_copy_keeps_the_name(world):
    world.send_everything(world.file("a"))
    second = f"Source: iMessage/mac{NEW_LINE}"
    world.send_everything(world.file("b", second, progressive=True))
    world.run("--apply")
    world.immich.find("a.jpg")["isFavorite"] = True
    assert world.clean(1).succeeded == 1
    photo = world.immich.find("a.jpg")
    assert caption(photo) == renamed("Jordan") + NEW_LINE_RENAMED
    world.run("--undo", "--apply")
    assert caption(photo) == ORIGINAL + NEW_LINE


def test_name_that_was_matched_stays_linked_in_the_kept_copy(world):
    world.contact("Sam Rivera", ("google_chat", "email", "sam@example.com", "Sam"))
    world.send_everything(world.file("a"))
    text = 'Source: Google/alex/chat\n  - Sam in "Work"'
    world.send_everything(world.file("b", text, progressive=True))
    world.run("--apply", "--match-names")
    world.immich.find("a.jpg")["isFavorite"] = True
    assert world.clean(1).succeeded == 1
    world.run("--apply")
    expected = renamed("Jordan") + "\n" + text.replace("Sam", "Sam Rivera")
    assert caption(world.immich.find("a.jpg")) == expected


def test_dry_run_leaves_the_list_of_uploads_alone(world, monkeypatch, tmp_path):
    path = tmp_path / "other/uploads.db"
    monkeypatch.setenv("UPLOAD_DATABASE_PATH", str(path))
    world.photo(ORIGINAL)
    world.run()
    assert not path.exists()


def test_deleted_captions_file_does_not_stop_uploads(world):
    world.upload(world.file("a"))
    world.run("--apply")
    (world.data / "captions.db").unlink()
    assert world.upload(world.file("b", progressive=True)).returncode == 0


@pytest.mark.parametrize(
    "current, edited",
    [
        (renamed("Jordan"), False),
        (renamed("Jordan") + NEW_LINE, False),
        (renamed("Jordan").replace("Source", "My source"), True),
        (renamed("Jo"), True),
        ("Source: iMessage/mac", True),
    ],
)
def test_what_counts_as_an_edit(current, edited):
    saved = Saved(ORIGINAL, renamed("Jordan"), ORIGINAL)
    assert saved.is_edited(current) == edited


def test_discord_captions_without_a_sender(world):
    """The files from before are enough to correct the captions."""
    old = 'Source: Discord/jane\n  - in "DM with riley_m": "Hi"'
    new = 'Source: Discord/jane\n  - {}in "DM with {}": "Hi"'
    contact = world.contact("Riley", ("vcard", "phone", "+14045550177", "riley_m"))
    file = world.file("a", old)
    world.upload(file)
    photo = world.immich.find("a.jpg")
    world.run("--apply", "--match-names")
    assert caption(photo) == new.format("", "Riley")

    world.upload(world.file("b", old, progressive=True))
    assert caption(photo) == new.format("me ", "Riley")
    world.rename(contact, "Riley Moss")
    world.run("--apply", "--match-names")
    assert caption(photo) == new.format("me ", "Riley Moss")
    world.run("--undo", "--apply")
    assert caption(photo) == new.format("me ", "riley_m")


def test_google_voice_captions_without_a_sender(world):
    text = 'Source: Google/jane/voice\n  - {}in "DM with {}"'
    world.upload(world.file("a", text.format("", PHONE)))
    photo = world.immich.find("a.jpg")
    second = world.file("b", text.format("me ", PHONE), progressive=True)
    world.upload(second)
    assert caption(photo) == text.format("me ", PHONE)

    # With contact names, it stays as it is
    photo["exifInfo"]["description"] = text.format("", PHONE)
    world.run("--apply")
    assert caption(photo) == text.format("", "Jordan")
    world.upload(second)
    assert caption(photo) == text.format("", "Jordan")


def test_combined_messages_without_a_conversation(world):
    old = f"Source: Google/jane/photos\n+iMessage/mac: {PHONE}"
    new = old + f' in "DM with {PHONE}": "Hi"'
    first = world.file("a", old)
    world.upload(first)
    photo = world.immich.find("a.jpg")
    second = world.file("b", new, progressive=True)
    world.upload(second)
    assert caption(photo) == new
    world.upload(first)
    assert caption(photo) == new

    # With contact names, it stays as it is
    photo["exifInfo"]["description"] = old
    world.run("--apply")
    assert caption(photo) == old.replace(PHONE, "Jordan")
    world.upload(second)
    assert caption(photo) == old.replace(PHONE, "Jordan")


def test_sending_an_old_discord_file_again_corrects_its_caption(world):
    file = world.file("a", 'Source: Discord/jane\n  - in "Trip"')
    world.upload(file)
    photo = world.immich.find("a.jpg")
    photo["exifInfo"]["description"] = 'Source: Discord/jane\n  - in "Trip"'
    world.upload(file)
    assert caption(photo) == 'Source: Discord/jane\n  - me in "Trip"'
