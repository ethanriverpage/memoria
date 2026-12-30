"""Bringing descriptions and dates of several copies together."""

from datetime import datetime

import pytest

from common.upload.details import Details, find_improvements, merge_descriptions

CHAT = 'Source: Google/x/chat\n  - Ann in "One": "Hi"'

SNAP = 'Source: Snapchat/jane_doe/messages\n  - {} in "DM with friend": "Hi"'
SNAP_ME = '\n  - me in "DM with friend": "Hi"'
INSTA = "Source: Instagram/jane_doe/messages"
JANE, BO, ME = (f'\n  - {name} in "Trip": "Hi"' for name in ("Jane Doe", "Bo", "me"))
BO_CHAT, ME_CHAT = (f'\n  - {name} in "Bo"' for name in ("Bo", "me"))

DISCORD = 'Source: Discord/jane\n  - {}in "DM with friend": "Seen in "x""'
BO_DISCORD = '\n  - bo in "DM with friend": "Seen in "x""'
VOICE = "Source: Google/jane/voice"
NOBODY, ANN, I = (f'\n  - {name}in "Trip"' for name in ("", "Ann ", "me "))
PHOTOS = "Source: Google/jane/photos"
IN_ONE, IN_TWO = (
    f'\n+iMessage/mac: Ann in "{name}": "Look (2024)"'
    for name in ("DM with Ann", "Two")
)


@pytest.mark.parametrize(
    "current, other, result",
    [
        ("", CHAT, CHAT),
        (CHAT, "", CHAT),
        (CHAT, CHAT + "  \n", CHAT),
        (
            CHAT,
            'Source: Google/x/chat\n  - Bo in "Two"',
            CHAT + '\n  - Bo in "Two"',
        ),
        (CHAT, "Source: iMessage/mac", CHAT + "\nSource: iMessage/mac"),
        (CHAT + "\nSource: iMessage/mac", "Source: iMessage/mac", None),
        # Groups used to be written like a person
        (
            'Source: iMessage/a\n  - Ann in "DM with Trip": "Hi"',
            'Source: iMessage/a\n  - Ann in "Trip": "Hi"',
            None,
        ),
        # The owner used to be there with their username or display name
        (SNAP.format("Jane_doe"), SNAP.format("me"), None),
        (SNAP.format("me"), SNAP.format("jane_doe"), None),
        (SNAP.format("friend"), SNAP.format("me"), SNAP.format("friend") + SNAP_ME),
        (INSTA + JANE, INSTA + ME, None),
        (INSTA + ME, INSTA + JANE, None),
        (INSTA + JANE, INSTA + ME + BO, INSTA + JANE + BO),
        (INSTA + JANE + BO, INSTA + ME + BO, None),
        # Someone else sent the same photo
        (INSTA + BO, INSTA + ME + BO, INSTA + BO + ME),
        (INSTA + BO_CHAT, INSTA + ME_CHAT, INSTA + BO_CHAT + ME_CHAT),
        (INSTA + JANE, INSTA + ME_CHAT, INSTA + JANE + ME_CHAT),
        # Another platform always had "me", or doesn't use it
        (CHAT, CHAT.replace("Ann", "me"), CHAT + '\n  - me in "One": "Hi"'),
        # There used to be no sender. On Discord that was always the owner
        (DISCORD.format(""), DISCORD.format("me "), DISCORD.format("me ")),
        (DISCORD.format("me "), DISCORD.format(""), None),
        (DISCORD.format(""), "", DISCORD.format("me ")),
        (DISCORD.format(""), DISCORD.format("bo "), DISCORD.format("me ") + BO_DISCORD),
        (DISCORD.format(""), CHAT, DISCORD.format("me ") + "\n" + CHAT),
        (VOICE + NOBODY, VOICE + ANN, VOICE + ANN),
        (VOICE + ANN, VOICE + NOBODY, None),
        (VOICE + NOBODY, "", None),
        (VOICE + NOBODY, VOICE + I + ANN, VOICE + I + ANN),
        (VOICE + NOBODY + I, VOICE + I, VOICE + I),
        (VOICE + I, VOICE + ANN, VOICE + I + ANN),
        (
            VOICE + NOBODY,
            VOICE + '\n  - me in "Two"',
            VOICE + NOBODY + '\n  - me in "Two"',
        ),
        # Someone unknown stays unknown elsewhere
        (
            CHAT.replace("Ann ", ""),
            CHAT,
            CHAT.replace("Ann ", "") + '\n  - Ann in "One": "Hi"',
        ),
        # Messages that were combined from another source
        (
            PHOTOS + '\n+Discord/jane: in "x": "Hi"',
            PHOTOS + '\n+Discord/jane: me in "x": "Hi"',
            PHOTOS + '\n+Discord/jane: me in "x": "Hi"',
        ),
        (
            PHOTOS + '\n+././voice: jane in "Ann"',
            "",
            PHOTOS + '\n+././voice: me in "Ann"',
        ),
        (PHOTOS + '\n+./bo/voice: jane in "Ann"', "", None),
        (
            CHAT + '\n+Google/jane/voice: jane in "Ann"',
            "",
            CHAT + '\n+Google/jane/voice: me in "Ann"',
        ),
        *[
            (f"{source}\n{old}", f"{source}\n{new}", f"{source}\n{new}")
            for source, old, new in [
                (PHOTOS, "+Discord/jane", "+Discord/jane: me"),
                (
                    PHOTOS,
                    "+Discord/jane: (2024-01-02)",
                    "+Discord/jane: me (2024-01-02)",
                ),
                (PHOTOS, "+././voice: jane", "+././voice: me"),
                (
                    "Source: iMessage/mac",
                    "+Google/jane/voice: jane (2024-01-02)",
                    "+Google/jane/voice: me (2024-01-02)",
                ),
            ]
        ],
        (PHOTOS + "\n+././voice: Ann\n+././chat: jane\n+iMessage/mac", "", None),
        # Combined messages used to have no conversation, and some had no sender
        (PHOTOS + "\n+iMessage/mac: Ann", PHOTOS + IN_ONE, PHOTOS + IN_ONE),
        (PHOTOS + "\n+iMessage/mac", PHOTOS + IN_ONE, PHOTOS + IN_ONE),
        (
            PHOTOS + "\n+iMessage/mac: Ann (2024-01-02)",
            PHOTOS + IN_ONE + IN_TWO,
            PHOTOS + IN_ONE + IN_TWO,
        ),
        (
            PHOTOS + "\n+iMessage/mac: (2024-01-02)\n+Discord/x",
            PHOTOS + IN_ONE,
            PHOTOS + IN_ONE + "\n+Discord/x: me",
        ),
        (PHOTOS + IN_ONE, PHOTOS + "\n+iMessage/mac: Ann", None),
        (PHOTOS + IN_ONE, PHOTOS + "\n+iMessage/mac", None),
        (PHOTOS + IN_ONE + "\n+iMessage/mac: Ann", PHOTOS + IN_ONE, PHOTOS + IN_ONE),
        (
            PHOTOS + "\n+././voice: jane",
            PHOTOS + '\n+././voice: me in "DM with Ann"',
            PHOTOS + '\n+././voice: me in "DM with Ann"',
        ),
        (
            PHOTOS + "\n+Snapchat/jane_doe/messages: jane_doe",
            PHOTOS + '\n+Snapchat/jane_doe/messages: me in "DM with Bo"',
            PHOTOS + '\n+Snapchat/jane_doe/messages: me in "DM with Bo"',
        ),
        # Someone else, another device, or the same photo in another source
        (
            PHOTOS + "\n+iMessage/mac: Bo",
            PHOTOS + IN_ONE,
            PHOTOS + "\n+iMessage/mac: Bo" + IN_ONE,
        ),
        (
            PHOTOS + "\n+iMessage/phone: Ann",
            PHOTOS + IN_ONE,
            PHOTOS + "\n+iMessage/phone: Ann" + IN_ONE,
        ),
        (
            PHOTOS + "\n+iMessage/mac: Ann",
            CHAT + IN_ONE,
            PHOTOS + "\n+iMessage/mac: Ann\n" + CHAT + IN_ONE,
        ),
        # Written by the user or by a camera
        ("Our holiday", CHAT, "Our holiday"),
        (CHAT, "Our holiday", CHAT),
    ],
)
def test_merge_descriptions(current, other, result):
    merged = merge_descriptions(current, [other])
    assert merged == (current if result is None else result)
    assert merge_descriptions(merged, [other]) == merged


def asset(utc, local):
    return {
        "exifInfo": {"dateTimeOriginal": utc, "description": ""},
        "localDateTime": local,
    }


NOON = "2021-07-25T12:30:00.000Z"


@pytest.mark.parametrize(
    "utc, local, taken, result",
    [
        ("2021-07-25T10:30:00+00:00", NOON, (12, 30, 41), "2021-07-25T12:30:41+02:00"),
        # A video, which holds UTC
        ("2021-07-25T10:30:00+00:00", NOON, (10, 30, 41), "2021-07-25T12:30:41+02:00"),
        ("2021-07-25T18:00:00+00:00", NOON, (12, 30, 41), "2021-07-25T12:30:41-05:30"),
        ("2021-07-25T10:30:00+00:00", NOON, (12, 31, 41), None),
        ("2021-07-25T10:30:00+00:00", NOON, (12, 30, 0), None),
        ("2021-07-25T10:30:07+00:00", "2021-07-25T12:30:07.000Z", (12, 30, 41), None),
        (None, NOON, (12, 30, 41), None),
    ],
)
def test_exact_time(utc, local, taken, result):
    copy = Details(taken=datetime(2021, 7, 25, *taken))
    changes = find_improvements(asset(utc, local), [copy])
    assert changes.get("dateTimeOriginal") == result
