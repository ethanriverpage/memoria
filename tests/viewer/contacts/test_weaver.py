"""Tests for contacts from Weaver, on a real database and a local web server."""

import sqlite3
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import viewer.db.connection as connection
from viewer.contacts.weaver import normalize_url
from viewer.db import close_pool, get_connection, get_transaction, init_database, init_pool

TOKEN = "wvr_pat_test"
CARDS = """BEGIN:VCARD
VERSION:4.0
UID:1
FN:Alex Rivera
TEL;VALUE=uri:tel:+14045550101
EMAIL:alex@example.com
END:VCARD
BEGIN:VCARD
VERSION:4.0
UID:2
FN:Sam Lee
EMAIL:sam@example.com
END:VCARD
"""


@pytest.fixture
def weaver():
    """A stand-in for Weaver. Change `reply` to answer something else."""

    class Handler(BaseHTTPRequestHandler):
        reply = None  # Instead of Weaver's own answers
        requests = []

        def do_GET(self):
            self.requests.append((self.path, self.headers.get("Authorization")))
            if Handler.reply:
                status, headers, body = Handler.reply
            elif self.path == "/api/v1/token":
                status, headers, body = 200, {"Content-Type": "application/json"}, "{}"
            else:
                status, headers, body = 200, {"Content-Type": "text/vcard; charset=utf-8"}, CARDS
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{server.server_port}"
    yield Handler
    server.shutdown()
    server.server_close()


@pytest.fixture
def client(tmp_path):
    """A client on a database where Alex is two contacts."""
    from fastapi.testclient import TestClient
    from viewer.api.server import app

    original_path = connection._DATABASE_PATH
    init_database(tmp_path / "messages.db")
    init_pool(max_size=2)
    with get_transaction() as conn:
        conn.executescript(
            """
            INSERT INTO contacts (id, display_name) VALUES ('phone', '+14045550101'), ('mail', 'alexr');
            INSERT INTO contact_identities (id, contact_id, platform, identity_type, identity_value) VALUES
                ('i1', 'phone', 'imessage', 'phone', '+14045550101'),
                ('i2', 'mail', 'google_chat', 'email', 'alex@example.com');
            """
        )
    yield TestClient(app)
    close_pool()
    connection._DATABASE_PATH = original_path


def _connect(client, url):
    return client.put("/api/weaver", json={"url": url, "token": TOKEN})


@pytest.fixture
def connected(client, weaver):
    """Weaver, with Memoria connected to it."""
    assert _connect(client, weaver.url).status_code == 200
    return weaver


def _suggestions(client):
    return client.get("/api/contacts/suggested-matches").json()["items"]


def test_updates_and_adds_contacts(client, connected):
    result = client.post("/api/weaver/sync").json()

    assert connected.requests[-1] == ("/export/vcard", f"Bearer {TOKEN}")
    assert (result["contacts_created"], result["contacts_updated"]) == (1, 1)
    assert client.get("/api/contacts/phone").json()["display_name"] == "Alex Rivera"
    assert client.get("/api/contacts?search=Sam Lee").json()["total"] == 1


def _sync(client):
    return client.post("/api/weaver/sync").json()


def _add(*contacts, rejected=(), pending=()):
    """Add contacts with an ID, identity type and identity value, and suggestions."""
    with get_transaction() as conn:
        for id, kind, value in contacts:
            conn.execute("INSERT INTO contacts (id, display_name) VALUES (?, ?)", (id, value))
            conn.execute(
                """INSERT INTO contact_identities
                   (id, contact_id, platform, identity_type, identity_value)
                   VALUES (?, ?, 'imessage', ?, ?)""",
                (f"i-{id}", id, kind, value),
            )
        for status, pairs in (("rejected", rejected), ("pending", pending)):
            for a, b in pairs:
                conn.execute(
                    """INSERT INTO suggested_matches
                       (id, contact_a_id, contact_b_id, confidence, status)
                       VALUES (?, ?, ?, 0.95, ?)""",
                    (f"{a}-{b}", a, b, status),
                )


def _owner(value):
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT contact_id FROM contact_identities WHERE identity_value = ?", (value,)
        ).fetchall()
    [row] = rows
    return row["contact_id"]


def _card(name, *lines):
    return "\n".join(["BEGIN:VCARD", "VERSION:4.0", f"FN:{name}", *lines, "END:VCARD", ""])


def _reply(weaver, *cards):
    weaver.reply = (200, {"Content-Type": "text/vcard"}, "".join(cards))


def test_contacts_on_one_card_are_merged(client, connected):
    _add(pending=[("mail", "phone")])

    result = _sync(client)

    assert (result["contacts_merged"], result["matches_suggested"]) == (1, 0)
    assert _owner("alex@example.com") == _owner("+14045550101") == "phone"
    assert client.get("/api/contacts/phone").json()["display_name"] == "Alex Rivera"
    assert _suggestions(client) == []
    [merge] = client.get("/api/merge-history").json()["items"]
    assert (merge["merge_type"], merge["reason"]) == ("auto:weaver", "Same person in Weaver")


def _sources(client, contact_id):
    return client.get(f"/api/contacts/{contact_id}").json()["platforms"]


def test_shows_what_is_in_weaver(client, connected):
    _add(("other", "email", "other@example.com"))
    _sync(client)

    alex = client.get("/api/contacts/phone").json()
    assert alex["platforms"] == ["google_chat", "imessage", "weaver"]
    assert all(identity["in_weaver"] for identity in alex["identities"])
    # Only known from Weaver, so not shown as a vCard
    assert _sources(client, _owner("sam@example.com")) == ["weaver"]
    assert _sources(client, "other") == ["imessage"]


@pytest.mark.parametrize(
    "platform, total", [("weaver", 2), ("weaver,imessage", 3), ("imessage", 2), ("snapchat", 0)]
)
def test_filters_by_weaver(client, connected, platform, total):
    _add(("other", "email", "other@example.com"))
    _sync(client)

    assert client.get(f"/api/contacts?platform={platform}").json()["total"] == total


def test_forgets_what_is_no_longer_in_weaver(client, connected):
    _sync(client)
    _reply(connected, _card("Sam Lee", "EMAIL:sam@example.com"))
    _sync(client)

    assert _sources(client, "phone") == ["google_chat", "imessage"]
    assert _sources(client, _owner("sam@example.com")) == ["weaver"]


def test_suggestions_show_weaver(client, connected, monkeypatch):
    monkeypatch.setattr("viewer.contacts.weaver._merge", lambda *args: False)
    _sync(client)

    [suggestion] = _suggestions(client)
    assert suggestion["contact_a"]["platforms"][-1] == "weaver"


def test_adds_the_column_to_older_databases(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "_DATABASE_PATH", None)
    path = tmp_path / "old.db"
    init_database(path)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("ALTER TABLE contact_identities DROP COLUMN in_weaver")
    init_database(path)
    with closing(sqlite3.connect(path)) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(contact_identities)")}
    assert "in_weaver" in columns


def test_updating_again_changes_nothing(client, connected):
    _sync(client)
    result = _sync(client)

    for count in ("contacts_created", "identities_added", "contacts_merged", "matches_suggested"):
        assert result[count] == 0


def test_respects_a_rejection(client, connected):
    _add(rejected=[("mail", "phone")])

    result = _sync(client)

    assert (result["contacts_merged"], result["matches_suggested"]) == (0, 0)
    assert _owner("alex@example.com") == "mail"


def test_a_contact_split_from_another_stays_separate(client, connected):
    _sync(client)
    client.post("/api/contacts/phone/unmerge", json={"identity_id": "i2"})
    separate = _owner("alex@example.com")
    assert separate != "phone"

    assert _sync(client)["contacts_merged"] == 0
    assert _owner("alex@example.com") == separate


@pytest.mark.parametrize("rejected", [("other", "mail"), ("mail", "other")])
@pytest.mark.parametrize("pending", [[], [("phone", "other")], [("other", "phone")]])
def test_a_rejection_outlives_merges(client, connected, rejected, pending):
    _add(("other", "email", "other@example.com"), rejected=[rejected], pending=pending)
    _reply(
        connected,
        _card("Alex", "TEL:+14045550101", "EMAIL:alex@example.com", "EMAIL:other@example.com"),
    )

    _sync(client)
    # Now "mail" is gone, and only what the merge kept of the rejection is left
    _sync(client)

    assert _owner("alex@example.com") == "phone"
    assert _owner("other@example.com") == "other"


def test_people_who_share_a_number_are_not_joined(client, connected):
    _add(("home", "phone", "+14045550199"), ("dad", "email", "dad@example.com"))
    _reply(
        connected,
        _card("Mom", "TEL:+14045550199", "TEL:+14045550101", "EMAIL:alex@example.com"),
        _card("Dad", "TEL:+14045550199", "EMAIL:dad@example.com"),
    )

    result = _sync(client)

    assert (result["contacts_merged"], result["matches_suggested"]) == (1, 2)
    owners = [_owner(v) for v in ("+14045550101", "alex@example.com", "+14045550199", "dad@example.com")]
    assert owners == ["phone", "phone", "home", "dad"]


def test_me_stays_me(client, connected):
    with get_transaction() as conn:
        conn.execute("UPDATE contacts SET is_me = 1 WHERE id = 'mail'")

    assert _sync(client)["contacts_merged"] == 1
    assert _owner("+14045550101") == "mail"


def _set_old_me():
    with get_transaction() as conn:
        conn.execute("INSERT INTO contacts (id, display_name, is_me) VALUES ('me', 'old_name (Me)', 1)")
        conn.execute(
            """INSERT INTO contact_identities
               (id, contact_id, platform, identity_type, identity_value)
               VALUES ('i-me', 'me', 'instagram', 'username', 'old_name')"""
        )


def test_me_can_be_a_contact_from_weaver(client, connected):
    _set_old_me()
    _sync(client)

    me = client.post("/api/contacts/phone/set-as-me").json()

    assert (me["is_me"], me["display_name"]) == (True, "Alex Rivera")
    assert _owner("old_name") == "phone"
    assert client.get("/api/contacts/me").status_code == 404
    _sync(client)
    assert client.get("/api/contacts/phone").json()["display_name"] == "Alex Rivera"


def test_me_can_be_renamed(client, connected):
    _set_old_me()

    client.patch("/api/contacts/me", json={"display_name": "Alex R."})
    assert client.get("/api/contacts/me").json()["display_name"] == "Alex R."

    # The name that the user entered counts more than the one from Weaver
    _sync(client)
    client.post("/api/contacts/phone/set-as-me")
    assert client.get("/api/contacts/phone").json()["display_name"] == "Alex R."


def test_a_failed_merge_is_suggested(client, connected, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr("viewer.contacts.weaver.ContactMerger.merge", fail)
    result = _sync(client)

    assert (result["contacts_merged"], result["matches_suggested"]) == (0, 1)


def test_keeps_a_name_set_by_the_user(client, connected):
    client.patch("/api/contacts/phone", json={"display_name": "Lexi"})
    client.post("/api/weaver/sync")

    assert client.get("/api/contacts/phone").json()["display_name"] == "Lexi"


@pytest.mark.parametrize(
    "reply, message",
    [
        ((401, {}, ""), "didn't accept the token"),
        ((403, {}, ""), "read scope"),
        ((302, {"Location": "http://127.0.0.1:1/login"}, ""), "redirects"),
        ((500, {}, ""), "HTTP 500"),
        ((404, {}, ""), "doesn't seem to be Weaver"),
        ((200, {"Content-Type": "text/html"}, "<html>"), "doesn't seem to be Weaver"),
    ],
)
def test_explains_errors(client, connected, reply, message):
    connected.reply = reply
    for response in (client.post("/api/weaver/sync"), _connect(client, connected.url)):
        assert response.status_code == 502
        assert message in response.json()["detail"]["error"]["message"]
        assert TOKEN not in response.text


def test_connecting_checks_and_never_returns_the_token(client, weaver):
    assert client.get("/api/weaver").json()["connected"] is False

    response = _connect(client, f" {weaver.url}/ ")

    assert response.json() == {"connected": True, "url": weaver.url, "last_synced_at": None}
    assert weaver.requests[-1] == ("/api/v1/token", f"Bearer {TOKEN}")
    assert TOKEN not in client.get("/api/weaver").text


def test_a_failed_change_keeps_the_connection(client, connected):
    response = _connect(client, "http://127.0.0.1:1")

    assert response.status_code == 502
    assert "host.docker.internal" in response.json()["detail"]["error"]["message"]
    assert client.get("/api/weaver").json()["url"] == connected.url


@pytest.mark.parametrize("url", ["", "ftp://example.com", "https://me:pw@example.com", "https://"])
def test_refuses_invalid_addresses(client, url):
    assert _connect(client, url).status_code == 400


def test_the_address_can_be_copied_from_the_console():
    assert normalize_url("weaver.example.com/console/") == "https://weaver.example.com"


def test_an_update_is_remembered_until_disconnected(client, connected):
    client.post("/api/weaver/sync")
    assert client.get("/api/weaver").json()["last_synced_at"]

    assert client.delete("/api/weaver").json()["connected"] is False
    assert client.post("/api/weaver/sync").status_code == 400
    assert client.get("/api/contacts/phone").json()["display_name"] == "Alex Rivera"
