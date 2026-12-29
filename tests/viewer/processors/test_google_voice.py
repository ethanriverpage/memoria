"""Tests for reading text messages of Google Voice."""

import pytest

from tests.helpers.sample_exports import SAMPLES
from viewer.db.enums import MessageType
from viewer.processors.google_voice import GoogleVoiceProcessor
from viewer.processors.types import NormalizedConversation

ME = "+14045550100"
SAM = "+14045550101"
KIM = "+14045550102"


def cite(phone, name):
    return (
        f'<cite class="sender vcard"><a class="tel" href="tel:{phone}">'
        f'<span class="fn">{name}</span></a></cite>'
    )


def message(phone, name, text="", more="", time="2024-03-01T12:30:00.123-05:00"):
    if name == "Me":
        name = '<abbr class="fn" title="">Me</abbr>'
        sender = f'<cite class="sender vcard"><a class="tel" href="tel:{phone}">{name}</a></cite>'
    else:
        sender = cite(phone, name)
    return (
        f'<div class="message"><abbr class="dt" title="{time}">x</abbr>: {sender}: '
        f"<q>{text}</q>{more}</div>"
    )


@pytest.fixture
def export(tmp_path):
    path = tmp_path / "google-alexrivera-20240401"
    (path / "Takeout/Voice/Calls").mkdir(parents=True)
    return path


def add(export, who, *messages, participants=(), number=1):
    kind = who if who == "Group Conversation" else f"{who} - Text"
    listed = "".join(cite(*person) for person in participants)
    people = f'<div class="participants">Group conversation with: {listed}</div>' if listed else ""
    path = export / f"Takeout/Voice/Calls/{kind} - 2024-03-0{number}T17_30_00Z.html"
    path.write_text(
        f'<html><body>{people}<div class="hChatLog hfeed">{"".join(messages)}</div></body></html>',
        encoding="utf-8",
    )
    return path


def extract(export):
    records = list(GoogleVoiceProcessor().extract(export))
    conversations = [r for r in records if isinstance(r, NormalizedConversation)]
    return conversations, [r for r in records if not isinstance(r, NormalizedConversation)]


def test_sample():
    export = SAMPLES / "google-alexrivera-20251007"
    processor = GoogleVoiceProcessor()
    assert processor.detect(export) == (True, 1.0)
    conversations, messages = extract(export)
    assert len(messages) == processor.estimate_count(export) > 0
    attachments = [a for m in messages for a in m.attachments]
    assert attachments and all(a.exists() for a in attachments)
    assert {m.is_from_me for m in messages} == {True, False}
    assert {m.conversation_id for m in messages} == {c.platform_id for c in conversations}


def test_only_calls_are_no_messages(export):
    calls = export / "Takeout/Voice/Calls"
    for kind in ("Missed", "Placed", "Voicemail"):
        (calls / f"Sam - {kind} - 2024-03-01T17_30_00Z.html").write_text("<html></html>")
    assert GoogleVoiceProcessor().detect(export) == (False, 0.0)


def test_messages(export):
    add(
        export, "Sam",
        message(SAM, "Sam", "one<br>two &amp; three"),
        message(ME, "Me", "ok"),
    )
    (conversation,), (first, second) = extract(export)
    assert conversation.platform_id == SAM and not conversation.is_group
    assert conversation.participant_display_names == {SAM: "Sam"}
    assert first.text == "one\ntwo & three"
    assert first.timestamp.isoformat() == "2024-03-01T17:30:00.123000+00:00"
    assert (first.sender_identifier, first.is_from_me) == (SAM, False)
    assert (second.sender_identifier, second.is_from_me) == (ME, True)
    assert GoogleVoiceProcessor().get_me_identity(export).identifier == ME


def test_files_of_one_conversation(export):
    """Every file is only a part, and one with sent messages only has a name."""
    add(export, "Sam", message(SAM, "Sam", "hi"))
    add(export, "Sam", message(ME, "Me", "hello"), number=2)
    add(export, SAM, message(ME, "Me", "again"), number=3)
    conversations, messages = extract(export)
    assert {c.platform_id for c in conversations} == {SAM}
    assert len({m.generate_canonical_id() for m in messages}) == 3


def test_name_without_number(export):
    add(export, "Sam", message(ME, "Me", "hello"))
    (conversation,), _ = extract(export)
    assert conversation.participant_identifiers == ["Sam"]


def test_group(export):
    people = [(KIM, "Kim"), (SAM, "Sam")]
    add(export, "Group Conversation", message(SAM, "Sam", "hi"), participants=people)
    add(
        export, "Group Conversation", message(ME, "Me", "hey"),
        participants=people[::-1], number=2,
    )
    conversations, messages = extract(export)
    assert {c.platform_id for c in conversations} == {f"group:{SAM},{KIM}"}
    assert conversations[0].is_group and conversations[0].name == "Sam, Kim"
    assert messages[0].sender_identifier == SAM


def test_attachments(export):
    page = add(
        export, "Sam",
        message(SAM, "Sam", "", '<div><img src="Sam - Text - 2024-03-01T17_30_00Z-1-1" alt="x" /></div>'),
        message(SAM, "Sam", 'see <a href="https://example.com/a.jpg">this</a>', '<img src="gone" />'),
    )
    photo = page.with_name("Sam - Text - 2024-03-01T17_30_00Z-1-1.jpg")
    photo.write_bytes(b"x")
    _, (first, second) = extract(export)
    assert first.message_type == MessageType.MEDIA and first.text is None
    assert [a.source_path for a in first.attachments] == [photo]
    assert first.attachments[0].original_filename == photo.name
    assert [a.exists() for a in second.attachments] == [False]


def test_ids_do_not_depend_on_the_folder(export, tmp_path):
    add(export, "Sam", message(SAM, "Sam", "hi"), message(SAM, "Sam", "hi again"))
    ids = [m.generate_canonical_id() for m in extract(export)[1]]
    assert len(set(ids)) == 2
    moved = export.rename(tmp_path / "other")
    assert [m.generate_canonical_id() for m in extract(moved)[1]] == ids
