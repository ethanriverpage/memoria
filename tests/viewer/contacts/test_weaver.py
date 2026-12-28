"""Tests for contacts from Weaver, on a real database and a local web server."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import viewer.db.connection as connection
from viewer.contacts.weaver import normalize_url
from viewer.db import close_pool, get_transaction, init_database, init_pool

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


def test_one_card_for_two_contacts_is_suggested_not_merged(client, connected):
    assert client.post("/api/weaver/sync").json()["matches_suggested"] == 1

    [suggestion] = _suggestions(client)
    assert {suggestion["contact_a"]["id"], suggestion["contact_b"]["id"]} == {"phone", "mail"}


def test_updating_again_changes_nothing_and_respects_a_rejection(client, connected):
    client.post("/api/weaver/sync")
    [suggestion] = _suggestions(client)
    client.post(f"/api/contacts/suggested-matches/{suggestion['id']}/reject")

    result = client.post("/api/weaver/sync").json()

    assert result["contacts_created"] == result["identities_added"] == 0
    assert result["matches_suggested"] == 0
    assert _suggestions(client) == []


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
