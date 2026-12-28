"""Bringing descriptions and dates of several copies together."""

from datetime import datetime

import pytest

from common.upload.details import Details, find_improvements, merge_descriptions

CHAT = 'Source: Google/x/chat\n  - Ann in "One": "Hi"'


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
