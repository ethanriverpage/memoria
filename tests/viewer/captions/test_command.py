"""Tests for memoria captions, with a real database and the fake Immich."""

import json
import os
import signal
import stat
from uuid import uuid4

import pytest

import viewer.db.connection as connection
from tests.helpers.fake_immich import FakeImmich
from viewer.captions import people
from viewer.captions.command import main
from viewer.contacts.merger import ContactMerger
from viewer.db import get_connection, init_database

PHONE = "+14045550123"
ORIGINAL = f'Source: iMessage/mac\n  - {PHONE} in "DM with {PHONE}": "hi {PHONE}"'


def renamed(name):
    return f'Source: iMessage/mac\n  - {name} in "DM with {name}": "hi {PHONE}"'


class Setup:
    def __init__(self, folder, immich):
        self.data, self.immich = folder, immich

    def contact(self, name, *identities, me=False):
        id = str(uuid4())
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO contacts (id, display_name, is_me) VALUES (?, ?, ?)",
                (id, name, me),
            )
            for platform, type, value, *shown in identities:
                conn.execute(
                    """INSERT INTO contact_identities (id, contact_id, platform,
                       identity_type, identity_value, display_name)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (str(uuid4()), id, platform, type, value, shown[0] if shown else None),
                )
            conn.commit()
        return id

    def rename(self, id, name):
        with get_connection() as conn:
            conn.execute("UPDATE contacts SET display_name = ? WHERE id = ?", (name, id))
            conn.commit()

    def photo(self, caption, album="iMessage/mac"):
        asset = self.immich.upload(f"{uuid4()}.jpg", uuid4().bytes)
        asset["exifInfo"] = {"description": caption}
        albums = {a["name"]: a for a in self.immich.albums.values()}
        if album not in albums:
            self.immich.albums[str(uuid4())] = albums[album] = {
                "name": album,
                "assets": set(),
            }
        albums[album]["assets"].add(asset["id"])
        return asset

    def run(self, *args):
        return main(["--data", str(self.data), *args])


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "_DATABASE_PATH", None)
    monkeypatch.setattr(connection, "_pool", None)
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    init_database(data / "messages.db")
    with FakeImmich(tmp_path) as immich:
        for name, value in immich.environment().items():
            monkeypatch.setenv(name, value)
        yield Setup(data, immich)


def caption(asset):
    return asset["exifInfo"]["description"]


def test_merge_in_the_viewer_reaches_the_caption(setup):
    number = setup.contact(None, ("imessage", "phone", PHONE))
    card = setup.contact("Jordan Blake", ("vcard", "email", "jordan@example.com"))
    photo = setup.photo(ORIGINAL)

    assert setup.run("--apply") == 0
    assert caption(photo) == ORIGINAL  # A number without a name

    ContactMerger().merge(number, card)
    assert setup.run("--apply") == 0
    assert caption(photo) == renamed("Jordan Blake")


def test_dry_run_changes_nothing_and_prints_nothing_private(setup, capsys):
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    assert setup.run() == 0
    assert caption(photo) == ORIGINAL
    assert setup.immich.writes() == []
    output = capsys.readouterr().out
    assert "Would change: 1" in output
    assert PHONE not in output and "Jordan" not in output
    report = setup.data / "caption-changes.txt"
    assert renamed("Jordan Blake") in report.read_text()
    for file in (report, setup.data / "captions.db"):
        assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_rename_then_undo(setup):
    contact = setup.contact("Jordan", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    setup.run("--apply")
    setup.rename(contact, "Jordan Blake")
    setup.run("--apply")
    assert caption(photo) == renamed("Jordan Blake")

    before = len(setup.immich.writes())
    setup.run("--apply")
    assert len(setup.immich.writes()) == before  # Nothing left to do

    setup.run("--undo")
    assert caption(photo) == renamed("Jordan Blake")
    assert setup.run("--undo", "--apply") == 0
    assert caption(photo) == ORIGINAL


def test_works_after_the_viewer_data_was_deleted(setup):
    setup.contact("Jordan", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    setup.run("--apply")
    with get_connection() as conn:
        conn.execute("DELETE FROM contacts")
        conn.execute("DELETE FROM contact_identities")
        conn.commit()
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    setup.run("--apply")
    assert caption(photo) == renamed("Jordan Blake")


def test_edits_in_immich_are_kept(setup, capsys):
    contact = setup.contact("Jordan", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    setup.run("--apply")
    photo["exifInfo"]["description"] = "My own words"
    setup.rename(contact, "Jordan Blake")
    setup.run("--apply")
    setup.run("--undo", "--apply")
    assert caption(photo) == "My own words"
    assert "edited in Immich since: 1" in capsys.readouterr().out


def test_failed_write_is_done_next_time(setup):
    contact = setup.contact("Jordan", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    setup.run("--apply")
    setup.rename(contact, "Jordan Blake")
    setup.immich.fail = lambda method, path: (
        500 if method == "PUT" and path.startswith("/assets/") else None
    )
    assert setup.run("--apply") == 1
    assert caption(photo) == renamed("Jordan")
    setup.immich.fail = lambda method, path: None
    assert setup.run("--apply") == 0
    assert caption(photo) == renamed("Jordan Blake")
    setup.run("--undo", "--apply")
    assert caption(photo) == ORIGINAL


def test_names_need_the_option_and_stay_linked(setup):
    text = 'Source: Google/alex/chat\n  - Sam in "Work"'
    sam = setup.contact(
        "Sam Rivera", ("google_chat", "email", "sam@example.com", "Sam")
    )
    photo = setup.photo(text, "Google/alex/chat")
    setup.run("--apply")
    assert caption(photo) == text
    assert "  Sam\n" in (setup.data / "caption-changes.txt").read_text()

    setup.run("--apply", "--match-names")
    assert caption(photo) == text.replace("Sam", "Sam Rivera")

    # Another Sam doesn't change who this was
    setup.contact("Sam Lee", ("google_chat", "email", "lee@example.com", "Sam"))
    later = setup.photo(text, "Google/alex/chat")
    setup.rename(sam, "Samuel Rivera")
    setup.run("--apply", "--match-names")
    assert caption(photo) == text.replace("Sam", "Samuel Rivera")
    assert caption(later) == text


def test_instagram_group_named_like_a_person(setup):
    setup.contact("Jo Park", ("instagram", "username", "jo"))
    text = 'Source: Instagram/alex/messages\n  - me in "Jo"'
    photo = setup.photo(text, "Instagram/alex/messages")
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO conversations (id, platform, platform_id, name, is_group)
               VALUES ('c', 'instagram', 'c', 'Jo', TRUE)"""
        )
        conn.commit()
    setup.run("--apply")
    assert caption(photo) == text
    with get_connection() as conn:
        conn.execute("DELETE FROM conversations")
        conn.commit()
    setup.run("--apply")
    assert caption(photo) == text.replace("Jo", "Jo Park")


def test_what_is_left_alone(setup):
    setup.contact("Alex (Me)", ("imessage", "phone", PHONE), me=True)
    setup.contact("Jordan", ("imessage", "phone", "+14045550199"))
    mine = setup.photo(ORIGINAL)
    text = ORIGINAL.replace(PHONE, "+14045550199")
    other_album = setup.photo(text, "Holiday")
    shared = setup.photo(text)
    shared["ownerId"] = "someone else"
    setup.run("--apply")
    assert caption(mine) == ORIGINAL
    assert caption(other_album) == caption(shared) == text


def test_people_without_a_contact_are_listed(setup, capsys):
    setup.photo('Source: iMessage/a\n  - Riley in "Trip"')
    setup.photo('Source: Discord/alex\n  - in "DM with sam_w"', "Discord/alex")
    setup.run()
    output = capsys.readouterr().out
    assert "no contact matches: 2" in output and "Riley" not in output
    report = (setup.data / "caption-changes.txt").read_text()
    assert "  Riley\n  sam_w\n" in report and "Trip" not in report


def unmatched(setup, *captions, option=()):
    """Return who is listed without a contact, and who isn't clear."""
    for text in captions:
        setup.photo(text)
    assert setup.run(*option) == 0
    names = json.loads((setup.data / "caption-names.json").read_text())
    return names["unknown"], names["unclear"]


def test_groups_written_like_a_person_are_not_listed(setup):
    setup.contact("Mom", ("imessage", "phone", PHONE))
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO conversations (id, platform, platform_id, name, is_group)
               VALUES ('c', 'imessage', 'c', 'Lake Trip', TRUE)"""
        )
        conn.commit()
    unknown, unclear = unmatched(
        setup,
        'Source: iMessage/a\n  - Lake Trip in "DM with Lake Trip"',
        'Source: Google/a/voice\n  - in "DM with Ann Lee, Mom, +14045550188"',
        'Source: Google/a/voice\n  - in "DM with a@example.com, b@example.com"',
        "Source: iMessage/a\n  - Ann Lee & Bo Diaz",
        # One person each
        "Source: iMessage/a\n  - Cy Fox, Jr",
        "Source: iMessage/a\n  - Diaz, Bo",
    )
    assert unknown == ["Cy Fox, Jr", "Diaz, Bo"] and not unclear


@pytest.mark.parametrize("platform", ["vcard", "snapchat"])
def test_contact_from_another_platform(setup, platform):
    setup.contact("Riley Moss", (platform, "phone", "+14045550177", "Riley M"))
    same = 'Source: Google/a/voice\n  - in "DM with Riley Moss"'
    other = 'Source: Discord/a\n  - in "DM with Riley M"'
    assert unmatched(setup, same, other) == ([], ["Riley M"])
    photo = setup.photo(other)
    setup.run("--apply", "--match-names")
    assert caption(photo) == other.replace("Riley M", "Riley Moss")


def test_two_contacts_on_other_platforms_with_a_name(setup):
    for number in ("+14045550177", "+14045550178"):
        setup.contact("Riley Moss", ("vcard", "phone", number))
    text = 'Source: Google/a/voice\n  - in "DM with Riley Moss"'
    assert unmatched(setup, text, option=["--match-names"]) == ([], ["Riley Moss"])


def test_punctuation_in_full_names_only(setup):
    setup.contact("Cy Fox, Jr.", ("vcard", "phone", PHONE))
    setup.contact("samw", ("vcard", "phone", "+14045550177"))
    text = "Source: iMessage/a\n  - Cy Fox\\, Jr"
    photo = setup.photo(text)
    unknown, _ = unmatched(
        setup, "Source: Discord/a\n  - sam_w", option=["--apply", "--match-names"]
    )
    assert unknown == ["sam_w"]
    assert caption(photo) == "Source: iMessage/a\n  - Cy Fox, Jr."


def test_store_belongs_to_one_account(setup, capsys):
    setup.run()
    setup.immich.user = "another"
    assert setup.run("--apply") == 1
    assert "another Immich account" in capsys.readouterr().err


def test_missing_viewer_data(tmp_path, capsys):
    assert main(["--data", str(tmp_path / "nothing")]) == 1
    assert not (tmp_path / "nothing").exists()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
def test_stops_even_if_python_drops_the_signal(setup, monkeypatch):
    class Cleanup:
        def __del__(self):
            os.kill(os.getpid(), signal.SIGINT)
            for _ in range(1000):  # The handler runs in here
                pass

    class InterruptedDirectory(people.Directory):
        def __init__(self):
            super().__init__()
            Cleanup()

    monkeypatch.setattr(people, "Directory", InterruptedDirectory)
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    before = signal.getsignal(signal.SIGINT)
    try:
        assert setup.run("--apply", "--status-id", "captions_1") == 130
    finally:
        signal.signal(signal.SIGINT, before)
    status = json.loads((setup.data / "captions-status.json").read_text())
    assert status["state"] == "cancelled"
    assert caption(photo) == ORIGINAL
