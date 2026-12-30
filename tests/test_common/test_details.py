"""Bringing descriptions and dates of several copies together."""

from datetime import datetime

import pytest

from common.upload.details import Details, find_improvements, merge_descriptions

CHAT = 'Source: Google/x/chat\n  - Ann in "One": "Hi"'

SNAP = 'Source: Snapchat/jane_doe/messages\n  - {} in "DM with friend": "Hi"'
SNAP_ME = '\n  - me in "DM with friend": "Hi"'
INSTA = "Source: Instagram/jane_doe/messages"
JANE, BO, ME = (f'\n  - {name} in "Trip": "Hi"' for name in ("Jane Doe", "Bo", "me"))
DISCORD = 'Source: Discord/jane\n  - {}in "DM with bo": "a - in "b""'
BO_DISCORD = '\n  - bo in "DM with bo": "a - in "b""'
BO_CHAT, ME_CHAT = (f'\n  - {name} in "Bo"' for name in ("Bo", "me"))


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
        # On Discord there was no sender, as all messages were from the owner
        (DISCORD.format(""), DISCORD.format("me "), None),
        (DISCORD.format("me "), DISCORD.format(""), None),
        (DISCORD.format(""), DISCORD.format("bo "), DISCORD.format("") + BO_DISCORD),
        # Someone else sent the same photo
        (INSTA + BO, INSTA + ME + BO, INSTA + BO + ME),
        (INSTA + BO_CHAT, INSTA + ME_CHAT, INSTA + BO_CHAT + ME_CHAT),
        (INSTA + JANE, INSTA + ME_CHAT, INSTA + JANE + ME_CHAT),
        # Another platform always had "me", or doesn't use it
        (CHAT, CHAT.replace("Ann", "me"), CHAT + '\n  - me in "One": "Hi"'),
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
