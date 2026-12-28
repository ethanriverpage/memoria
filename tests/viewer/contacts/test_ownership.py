"""Tests that merging and splitting contacts keeps messages and chats consistent."""

import pytest

from viewer.contacts.matcher import ContactMatcher
from viewer.contacts.service import ContactService
from viewer.contacts.vcard_exporter import VCardExporter
from viewer.contacts.vcard_importer import VCardImporter
from viewer.db import get_connection, get_transaction


@pytest.fixture
def service(temp_db):
    """A service on a database where Me chats with Alex and Sam."""
    with get_transaction() as conn:
        conn.executescript(
            """
            INSERT INTO contacts (id, display_name, is_me) VALUES
                ('me', 'Me', 1), ('alex', 'Alex Rivera', 0), ('sam', 'Sam Lee', 0);
            INSERT INTO contact_identities
                (id, contact_id, platform, identity_type, identity_value, display_name) VALUES
                ('i-me', 'me', 'imessage', 'email', 'me@example.com', NULL),
                ('i-alex', 'alex', 'imessage', 'phone', '+14045550101', 'Alex Rivera'),
                ('i-alex2', 'alex', 'snapchat', 'username', 'alexr', 'Alex Rivera'),
                ('i-sam', 'sam', 'imessage', 'phone', '+14045550102', 'Sam Lee');
            INSERT INTO conversations (id, platform, platform_id, is_group, contact_id) VALUES
                ('c-alex', 'imessage', 'a', 0, 'alex'),
                ('c-snap', 'snapchat', 'b', 0, 'alex'),
                ('c-sam', 'imessage', 'c', 0, 'sam');
            INSERT INTO conversation_participants (id, conversation_id, identity_id) VALUES
                ('p1', 'c-alex', 'i-alex'), ('p2', 'c-alex', 'i-me'),
                ('p3', 'c-snap', 'i-alex2'), ('p4', 'c-sam', 'i-sam'), ('p5', 'c-sam', 'i-me');
            INSERT INTO messages
                (id, platform, conversation_id, sender_identity_id, timestamp, message_type,
                 text, is_from_me) VALUES
                ('m1', 'imessage', 'c-alex', 'i-alex', '2024-01-01T00:00:00+00:00', 'text', 'hi', 0),
                ('m2', 'snapchat', 'c-snap', 'i-alex2', '2024-01-02T00:00:00+00:00', 'text', 'yo', 0),
                ('m3', 'imessage', 'c-sam', 'i-sam', '2024-01-03T00:00:00+00:00', 'text', 'hey', 0);
            """
        )
    return ContactService()


def value(sql, *params):
    with get_connection() as conn:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else None


def test_claiming_the_only_identity_moves_messages_and_deletes_contact(service):
    assert service.claim_identity_as_me("i-sam") == "me"

    assert value("SELECT is_from_me FROM messages WHERE id = 'm3'") == 1
    assert value("SELECT contact_id FROM conversations WHERE id = 'c-sam'") is None
    assert value("SELECT COUNT(*) FROM contacts WHERE id = 'sam'") == 0
    assert value("SELECT message_count FROM contacts WHERE id = 'me'") == 1


def test_claiming_reports_missing_and_already_claimed(service):
    with pytest.raises(LookupError):
        service.claim_identity_as_me("nope")
    with pytest.raises(ValueError):
        service.claim_identity_as_me("i-me")


def test_set_as_me_leaves_one_me_and_no_chats_with_myself(service):
    service.set_as_me("sam")

    assert value("SELECT group_concat(id) FROM contacts WHERE is_me = 1") == "sam"
    assert value("SELECT COUNT(*) FROM conversations WHERE contact_id = 'sam'") == 0
    assert value("SELECT is_from_me FROM messages WHERE id = 'm3'") == 1


def test_unmerge_relinks_chat_and_is_not_undone_by_matching(service):
    new_id = service.unmerge_identity("alex", "i-alex2")

    assert value("SELECT contact_id FROM conversations WHERE id = 'c-snap'") == new_id
    assert value("SELECT contact_id FROM conversations WHERE id = 'c-alex'") == "alex"

    # Both are still called Alex Rivera
    service.generate_suggested_matches()
    assert value("SELECT COUNT(*) FROM contacts WHERE id = ?", new_id) == 1


def test_unmerging_from_me_gives_messages_back(service):
    service.claim_identity_as_me("i-sam")
    new_id = service.unmerge_identity("me", "i-sam")

    assert value("SELECT is_from_me FROM messages WHERE id = 'm3'") == 0
    assert value("SELECT contact_id FROM conversations WHERE id = 'c-sam'") == new_id


def test_merge_fills_in_missing_name_and_photo(service):
    with get_transaction() as conn:
        conn.execute("UPDATE contacts SET display_name = NULL WHERE id = 'sam'")
        conn.execute("UPDATE contacts SET photo_data = x'01' WHERE id = 'alex'")

    service.merge_contacts("alex", "sam")

    assert value("SELECT display_name FROM contacts WHERE id = 'sam'") == "Alex Rivera"
    assert value("SELECT photo_data FROM contacts WHERE id = 'sam'") == b"\x01"


def test_first_name_alone_is_suggested_and_full_name_is_merged(service):
    with get_transaction() as conn:
        conn.executescript(
            """
            INSERT INTO contacts (id, display_name) VALUES
                ('s1', 'Sarah'), ('s2', 'sarah'), ('k1', 'Max Moss'), ('k2', 'Max Moss'),
                ('k3', 'max moss');
            """
        )

    service.generate_suggested_matches()

    assert value("SELECT COUNT(*) FROM contacts WHERE id IN ('s1', 's2')") == 2
    assert value(
        "SELECT COUNT(*) FROM suggested_matches WHERE contact_a_id IN ('s1', 's2')"
        " AND contact_b_id IN ('s1', 's2')"
    ) == 1
    assert value("SELECT COUNT(*) FROM contacts WHERE id IN ('k1', 'k2', 'k3')") == 1


def test_suggestions_with_messages_come_first(service):
    with get_transaction() as conn:
        conn.executescript(
            """
            INSERT INTO contacts (id, display_name, message_count) VALUES
                ('none1', 'Sarah', 0), ('none2', 'sarah', 0),
                ('one1', 'Priya', 4), ('one2', 'priya', 0),
                ('both1', 'Joshua Blake', 1), ('both2', 'Josh Blake', 2);
            """
        )

    def pairs(suggestions):
        return [{s["contact_a"]["id"], s["contact_b"]["id"]} for s in suggestions]

    service.generate_suggested_matches()
    suggestions = service.get_suggested_matches()
    expected = [{"both1", "both2"}, {"one1", "one2"}, {"none1", "none2"}]
    assert pairs(suggestions) == expected
    # Messages count for more than a likelier match
    assert suggestions[0]["confidence"] < suggestions[1]["confidence"]

    # The limits drop the pairs without messages
    assert pairs(service.get_suggested_matches(limit=1)) == expected[:1]
    [kept] = ContactMatcher().generate_suggestions(limit=1)
    assert {kept.contact_a_id, kept.contact_b_id} == expected[0]


def test_consolidate_keeps_deleted_users_apart(service):
    with get_transaction() as conn:
        conn.execute(
            "INSERT INTO contacts (id, display_name) VALUES ('d1', 'Deleted User'), ('d2', 'Deleted User')"
        )
    service.merger.consolidate_by_name()
    assert value("SELECT COUNT(*) FROM contacts WHERE id IN ('d1', 'd2')") == 2


def test_clearing_a_name_shows_the_platform_name_again(service):
    service.update_display_name("alex", "Lex")
    assert service.get_contact("alex").display_name == "Lex"
    service.update_display_name("alex", "  ")
    assert service.get_contact("alex").display_name == "Alex Rivera"


def test_search_takes_wildcards_literally(service):
    assert service.list_contacts(search="%")[1] == 0
    assert service.list_contacts(search="alex_")[1] == 0
    assert service.list_contacts(search="alexr")[1] == 1


def test_similar_usernames_with_shared_letters_do_not_crash(service):
    with get_transaction() as conn:
        conn.executescript(
            """
            INSERT INTO contacts (id, display_name) VALUES
                ('r1', 'Jordan Blake'), ('r2', 'jordanblake');
            INSERT INTO contact_identities
                (id, contact_id, platform, identity_type, identity_value) VALUES
                ('ir2', 'r2', 'snapchat', 'username', 'jordanblake');
            """
        )
    assert ContactMatcher().generate_suggestions(auto_merge_exact=False)


@pytest.mark.parametrize(
    "line, field, expected",
    [
        ("item1.TEL;type=pref:(404) 555-0101", "phones", ["(404) 555-0101"]),
        ("tel;value=uri:tel:+1-404-555-0101;ext=5", "phones", ["+1-404-555-0101"]),
        ("item2.EMAIL;TYPE=\"a:b\":a@example.com", "emails", ["a@example.com"]),
        (r"FN:Rivera\, Alex", "name", "Rivera, Alex"),
        ("N:Rivera;Alex;J;;", "name", "Alex J Rivera"),
    ],
)
def test_vcard_lines(line, field, expected):
    vcard = {"name": None, "phones": [], "emails": [], "photo": None}
    VCardImporter()._parse_vcard_line(line, vcard, [])
    assert vcard[field] == expected


def test_vcard_wrapped_lines_and_data_photo():
    content = (
        "BEGIN:VCARD\r\nFN:Alexandra Mon\r\n tgomery\r\nTEL:+14045550101\r\n"
        "PHOTO:data:image/jpeg;base64,/9j/\r\n 4AAQ\r\nEND:VCARD\r\n"
    )
    vcards, _ = VCardImporter()._parse_vcards(content)
    assert vcards[0]["name"] == "Alexandra Montgomery"
    assert vcards[0]["photo"] == "/9j/4AAQ"


def test_vcard_export_can_be_imported_again(service):
    name = "Zoë; Rivera, " + "é" * 60
    service.update_display_name("alex", name)
    service.update_photo("alex", b"\xff\xd8" + bytes(200))

    content = VCardExporter().export_contact("alex")

    assert all(len(line.encode()) <= 75 for line in content.split("\r\n"))
    vcards, _ = VCardImporter()._parse_vcards(content)
    assert vcards[0]["name"] == name
    assert vcards[0]["phones"] == ["+1 (404) 555-0101"]
    assert len(vcards[0]["photo"]) > 200
