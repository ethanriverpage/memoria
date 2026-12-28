"""How Google Voice conversations are named in descriptions."""

import pytest

from processors.google_voice.preprocess import GoogleVoicePreprocessor
from processors.google_voice.processor import _conversation_label

PERSON = '<a class="tel" href="tel:{0}"><span class="fn">{1}</span></a>'


@pytest.mark.parametrize(
    "type, name, label",
    [
        ("group", "Ann Lee, Bo Diaz", "Ann Lee, Bo Diaz"),
        ("dm", "Ann Lee", "DM with Ann Lee"),
        ("dm", "Lee, Ann", "DM with Lee, Ann"),
    ],
)
def test_label(type, name, label):
    conversation = {"conversation_name": name, "conversation_type": type}
    assert _conversation_label(conversation) == label


def test_metadata_says_what_is_a_group(tmp_path):
    from tests.fixtures.media_samples import write_media_file

    calls = tmp_path / "in" / "Voice" / "Calls"
    calls.mkdir(parents=True)
    stem = "Group Conversation - 2021-01-01T12_00_00Z"
    write_media_file(calls / f"{stem}-1.jpg", "jpeg")
    people = PERSON.format("+14045550123", "Ann Lee") + PERSON.format(
        "+14045550124", "Bo Diaz"
    )
    (calls / f"{stem}.html").write_text(
        f"""<html><head><title>Group Conversation</title></head><body>
        <div class="participants">Group conversation with: {people}</div>
        <div class="hChatLog"><div class="message">
        <abbr class="dt" title="2021-01-01T12:00:00.000-05:00">Jan 1</abbr>
        <cite class="sender vcard">{PERSON.format("+14045550123", "Ann Lee")}</cite>
        <q></q><div><img src="{stem}-1" alt="MMS"/></div></div></div></body></html>"""
    )
    preprocessor = GoogleVoicePreprocessor(tmp_path / "in", tmp_path / "out")
    [conversation] = preprocessor.scan_conversations()
    assert conversation["conversation_type"] == "group"
