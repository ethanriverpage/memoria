"""Tests for finding people in captions, with captions made by memoria itself."""

import pytest

from common.dedup.description import (
    SourceEntry,
    build_description,
    build_image_description,
)
from viewer.captions.text import Person, rename_people

PHONE = "+14045550123"


def lines(caption):
    return caption.replace("&#xa;", "\n")


def rename(caption, **names):
    names = {PHONE: "Jordan Blake", **names}
    return rename_people(caption, lambda person: names.get(person.text))


def message(**values):
    values = {"processor": "iMessage", "username": "mac", **values}
    return SourceEntry(**values)


def test_direct_message():
    caption = lines(
        build_description(message(sender=PHONE, conversation=f"DM with {PHONE}"))
    )
    assert rename(caption) == (
        'Source: iMessage/mac\n  - Jordan Blake in "DM with Jordan Blake"'
    )


@pytest.mark.parametrize(
    "content",
    [f"call {PHONE}", f'{PHONE} in "DM with {PHONE}": "x"', 'say "hi": "you"', "a: b"],
)
@pytest.mark.parametrize("values", [{"sender": PHONE}, {"conversation": "Trip"}, {}])
def test_the_message_is_never_changed(content, values):
    caption = lines(build_description(message(content=content, **values)))
    expected = caption.replace(f"  - {PHONE}", "  - Jordan Blake", 1)
    if "sender" not in values:
        expected = caption
    assert rename(caption) == expected


def test_combined_sources():
    caption = lines(
        build_image_description(
            SourceEntry("Google", "alex", "photos"),
            [
                message(sender=PHONE, conversation="Trip", content="hi"),
                SourceEntry("Google", "alex", "voice", conversation=f"DM with {PHONE}"),
                SourceEntry("Google", "sam", "chat", sender="Jo", conversation="Work"),
            ],
        )
    )
    people = []
    rename_people(caption, people.append)
    assert people == [
        Person("iMessage", "", "Trip", True),
        Person("iMessage", "", PHONE),
        Person("Google", "voice", PHONE),
        Person("Google", "chat", "Work", True),
        Person("Google", "chat", "Jo"),
    ]
    assert rename(caption) == caption.replace(PHONE, "Jordan Blake")


def test_second_message_of_the_same_source_that_starts_with_a_number():
    caption = lines(
        build_image_description(
            message(sender="me", conversation="Trip"),
            [message(sender=PHONE, conversation="Family")],
        )
    )
    assert f"\n+{PHONE}" in caption
    assert '\n+Jordan Blake in "Family"' in rename(caption)


def test_lines_that_become_the_same_are_combined():
    caption = f'Source: iMessage/a\n  - {PHONE} in "Trip"\n  - Jordan in "Trip"'
    assert rename(caption, Jordan="Jordan Blake") == (
        'Source: iMessage/a\n  - Jordan Blake in "Trip"'
    )


def test_other_descriptions_stay():
    for text in ("", PHONE, f'My note\n  - {PHONE} in "Trip"', f"Source: {PHONE}"):
        assert rename(text) == text


def test_a_name_cannot_break_the_format():
    caption = f'Source: iMessage/a\n  - {PHONE} in "Trip"'
    assert rename(caption, **{PHONE: 'Al "Ace"\n Lee'}) == (
        "Source: iMessage/a\n  - Al 'Ace' Lee in \"Trip\""
    )


def test_several_sources_below_each_other():
    """As uploads write them, if another copy of the photo was somewhere else."""
    caption = (
        f'Source: iMessage/a\n  - {PHONE} in "Trip"\n'
        f'Source: Google/alex/chat\n  - {PHONE} in "Trip"\n  - Jo in "DM with Jo"'
    )
    people = []
    rename_people(caption, people.append)
    assert Person("Google", "chat", "Jo") in people
    assert Person("iMessage", "", "Jo") not in people
    # The same message in two sources stays in both
    assert rename(caption) == caption.replace(PHONE, "Jordan Blake")
