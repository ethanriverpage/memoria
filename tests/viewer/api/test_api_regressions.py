"""Tests for paging, search, filters and media, on a real database."""

import subprocess
from io import BytesIO

import pytest
from PIL import Image

import viewer.db.connection as connection
from viewer.db import close_pool, get_transaction, init_database, init_pool

SAME_TIME = "2024-03-01T12:00:00+00:00"


@pytest.fixture
def client(tmp_path):
    """A client on a database with chats on two platforms and a group."""
    from fastapi.testclient import TestClient
    from viewer.api.server import app

    original_path = connection._DATABASE_PATH
    init_database(tmp_path / "messages.db")
    init_pool(max_size=4)
    with get_transaction() as conn:
        conn.executescript(
            """
            INSERT INTO contacts (id, display_name, is_me) VALUES
                ('me', 'Me', 1), ('alex', 'Alex Rivera', 0), ('sam', 'Sam Lee', 0);
            INSERT INTO contact_identities
                (id, contact_id, platform, identity_type, identity_value, display_name) VALUES
                ('i-me', 'me', 'imessage', 'email', 'me@example.com', NULL),
                ('i-alex', 'alex', 'imessage', 'phone', '+14045550101', NULL),
                ('i-alex2', 'alex', 'snapchat', 'username', 'alexr', NULL),
                ('i-sam', 'sam', 'imessage', 'phone', '+14045550102', NULL);
            INSERT INTO conversations
                (id, platform, platform_id, is_group, name, contact_id, message_count,
                 last_message_at) VALUES
                ('c-alex', 'imessage', 'a', 0, NULL, 'alex', 12, '2024-03-01T12:00:00+00:00'),
                ('c-snap', 'snapchat', 'b', 0, NULL, 'alex', 1, '2024-04-01T00:00:00+00:00'),
                ('c-sam', 'imessage', 'c', 0, NULL, 'sam', 1, '2024-02-01T00:00:00+00:00'),
                ('c-group', 'imessage', 'd', 1, 'Hiking 100%', NULL, 2, '2024-01-01T00:00:00+00:00');
            INSERT INTO conversation_participants (id, conversation_id, identity_id) VALUES
                ('p1', 'c-alex', 'i-alex'), ('p2', 'c-alex', 'i-me'), ('p3', 'c-snap', 'i-alex2'),
                ('p4', 'c-sam', 'i-sam'), ('p5', 'c-group', 'i-alex'), ('p6', 'c-group', 'i-me');
            """
        )
        conn.executemany(
            """INSERT INTO messages (id, platform, conversation_id, sender_identity_id,
                                     timestamp, message_type, text)
               VALUES (?, 'imessage', 'c-alex', 'i-alex', ?, 'text', ?)""",
            [(f"m{i:02}", SAME_TIME, f"message {i}") for i in range(12)],
        )
        conn.executescript(
            """
            INSERT INTO messages (id, platform, conversation_id, sender_identity_id, timestamp,
                                  message_type, text, raw_metadata) VALUES
                ('sam1', 'imessage', 'c-sam', 'i-sam', '2024-02-01T23:59:59.500000+00:00', 'text',
                 'Lunch at <b>noon</b> on my birthday 🎉', NULL),
                ('snap1', 'snapchat', 'c-snap', 'i-alex2', '2024-04-01T00:00:00+00:00', 'text',
                 'hello', NULL),
                ('sys', 'imessage', 'c-group', 'i-alex', '2024-01-01T00:00:00+00:00', 'system',
                 NULL, '{"target_identifier": "(404) 555-0102"}');
            """
        )
    yield TestClient(app)
    close_pool()
    connection._DATABASE_PATH = original_path


def add_attachment(path, mime_type, attachment_id="att", message_id="sam1", filename=None):
    with get_transaction() as conn:
        conn.execute(
            """INSERT INTO attachments (id, message_id, source_path, original_filename, mime_type)
               VALUES (?, ?, ?, ?, ?)""",
            (attachment_id, message_id, str(path), filename or path.name, mime_type),
        )


def ids(response):
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_paging_does_not_lose_messages_with_the_same_time(client):
    seen, cursor = [], None
    while True:
        response = client.get(
            "/api/conversations/c-alex/messages",
            params={"limit": 5, **({"cursor": cursor} if cursor else {})},
        )
        seen += ids(response)
        cursor = response.json()["next_cursor"]
        if not cursor:
            break
    assert seen == [f"m{i:02}" for i in reversed(range(12))]


def test_around_pages_both_ways(client):
    response = client.get("/api/conversations/c-alex/messages?around=m05&limit=4")
    page = response.json()
    assert ids(response) == ["m04", "m05", "m06", "m07"]
    assert page["has_more"] and page["has_newer"]

    newer = client.get(
        "/api/conversations/c-alex/messages",
        params={"cursor": page["newer_cursor"], "direction": "newer", "limit": 100},
    )
    assert ids(newer) == ["m11", "m10", "m09", "m08"]
    older = client.get(
        "/api/conversations/c-alex/messages", params={"cursor": page["next_cursor"]}
    )
    assert ids(older) == ["m03", "m02", "m01", "m00"]


@pytest.mark.parametrize("cursor", ["nonsense", "e30=", "é"])
def test_bad_cursor_is_a_client_error(client, cursor):
    response = client.get("/api/conversations/c-alex/messages", params={"cursor": cursor})
    assert response.status_code == 400
    assert client.get("/api/search", params={"q": "message", "cursor": cursor}).status_code == 400


def test_removed_reaction_is_not_shown(client):
    with get_transaction() as conn:
        conn.executemany(
            """INSERT INTO messages (id, platform, conversation_id, sender_identity_id, timestamp,
                                     message_type, reaction_type, reaction_target_id)
               VALUES (?, 'imessage', 'c-alex', ?, ?, 'reaction', ?, 'm00')""",
            [
                ("r1", "i-alex", "2024-03-02T00:00:00+00:00", "love"),
                ("r2", "i-alex", "2024-03-03T00:00:00+00:00", "remove_love"),
                ("r3", "i-me", "2024-03-04T00:00:00+00:00", "emoji:🎉"),
            ],
        )
    reactions = client.get("/api/messages/m00").json()["reactions"]
    assert [(r["emoji"], r["count"], r["reactors"][0]["name"]) for r in reactions] == [
        ("🎉", 1, "Me")
    ]


def test_inline_reactions_name_the_contact(client):
    with get_transaction() as conn:
        conn.executescript(
            """
            INSERT INTO contacts (id, display_name) VALUES ('del', 'Deleted User');
            INSERT INTO contact_identities
                (id, contact_id, platform, identity_type, identity_value)
                VALUES ('i-del', 'del', 'instagram', 'username', 'deleted_user:chat_1');
            UPDATE messages SET raw_metadata =
                '{"inline_reactions": [{"reactor": "deleted_user:chat_1", "emoji": "❤"}]}'
                WHERE id = 'm00';
            """
        )
    reactor = client.get("/api/messages/m00").json()["reactions"][0]["reactors"][0]
    assert reactor == {"contact_id": "del", "name": "Deleted User"}


def test_system_message_names_its_target(client):
    assert client.get("/api/messages/sys").json()["raw_metadata"]["target_name"] == "Sam Lee"


@pytest.mark.parametrize(
    "query, found",
    [
        ("birthday lunch", True),  # any order
        ("birth", True),  # start of a word
        ('"my birthday"', True),
        ('"birthday my"', False),
        ("🎉", True),  # not in the index
        ("%", False),
        ("don't AND (", False),
    ],
)
def test_search_terms(client, query, found):
    response = client.get("/api/search", params={"q": query})
    assert response.status_code == 200
    assert [i["message_id"] for i in response.json()["items"]] == (["sam1"] if found else [])


def test_search_highlight_is_safe_html(client):
    item = client.get("/api/search?q=noon").json()["items"][0]
    assert "&lt;b&gt;<mark>noon</mark>&lt;/b&gt;" in item["highlight"]


def test_search_results_say_who_and_where(client):
    with get_transaction() as conn:
        conn.executescript(
            """
            UPDATE contacts SET photo_data = x'00' WHERE id = 'alex';
            INSERT INTO messages (id, platform, conversation_id, sender_identity_id, timestamp,
                                  message_type, text, is_from_me) VALUES
                ('w1', 'imessage', 'c-group', 'i-alex', '2024-05-01T00:00:00+00:00', 'text',
                 'waterfall', 0),
                ('w2', 'imessage', 'c-alex', 'i-me', '2024-05-02T00:00:00+00:00', 'text',
                 'waterfall', 1);
            """
        )
    mine, group = client.get("/api/search?q=waterfall").json()["items"]
    assert (mine["message_id"], mine["is_from_me"]) == ("w2", True)
    assert mine["conversation"]["type"] == "direct"
    # Whom I wrote to, not me
    assert mine["conversation"]["contact_name"] == "Alex Rivera"
    assert mine["conversation"]["contact_photo_url"] == "/api/media/contacts/alex/photo"
    assert (group["contact_name"], group["is_from_me"]) == ("Alex Rivera", False)
    assert group["conversation"]["type"] == "group"
    assert group["conversation"]["group_name"] == "Hiking 100%"
    assert group["conversation"]["participants"] == ["Alex Rivera"]


def test_end_date_includes_the_whole_day(client, tmp_path):
    Image.new("RGB", (4, 4)).save(tmp_path / "a.jpg")
    add_attachment(tmp_path / "a.jpg", "image/jpeg")
    assert client.get("/api/search?q=lunch&before=2024-02-01").json()["total"] == 1
    assert client.get("/api/search?q=lunch&before=2024-01-31").json()["total"] == 0
    assert client.get("/api/media/gallery?date_to=2024-02-01").json()["total"] == 1
    assert client.get("/api/media/gallery?date_to=soon").status_code == 400


def test_several_platforms_can_be_selected(client):
    def total(path):
        return client.get(path).json()["total"]

    assert total("/api/conversations?platform=imessage,snapchat") == 3
    assert total("/api/conversations?platform=snapchat") == 1
    assert total("/api/conversations?platform=imessage,snapchat&group_by_contact=false") == 4
    assert total("/api/contacts?platform=imessage,snapchat") == 3
    assert total("/api/search?q=hello&platform=imessage,snapchat") == 1


def test_grouped_conversation_platform_matches_its_id(client):
    items = client.get("/api/conversations?type=direct").json()["items"]
    alex = next(item for item in items if item["contact_id"] == "alex")
    assert (alex["id"], alex["platform"]) == ("c-snap", "snapchat")
    assert alex["message_count"] == 13


def test_contact_filter_hides_other_chats(client):
    assert set(ids(client.get("/api/conversations?contact_id=alex"))) == {"c-snap", "c-group"}


def test_conversation_search_is_literal_and_ignores_ids(client):
    assert ids(client.get("/api/conversations", params={"search": "100%"})) == ["c-group"]
    assert ids(client.get("/api/conversations", params={"search": "c-"})) == []


def test_group_participants_leave_me_out(client):
    group = client.get("/api/conversations/c-group").json()
    assert group["participants"] == ["Alex Rivera"]


def test_files_cannot_be_read_by_path(client, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    assert client.get("/api/media", params={"path": str(secret)}).status_code == 404
    assert client.get("/api/media/check", params={"path": str(secret)}).status_code == 404


def test_other_websites_get_no_cors_access(client):
    response = client.get("/api/stats", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_heic_with_unusual_name_is_upright(client, tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # Rotate by 90 degrees to show
    path = tmp_path / "фото “1”.heic"
    Image.new("RGB", (64, 32)).save(path, exif=exif)
    # pillow-heif applies the rotation when it saves or opens, so compare with that
    with Image.open(path) as image:
        from PIL import ImageOps

        expected = ImageOps.exif_transpose(image).size
    add_attachment(path, "image/heic")

    response = client.get("/api/media/attachments/att")

    assert response.headers["content-type"] == "image/jpeg"
    assert Image.open(BytesIO(response.content)).size == expected


@pytest.mark.parametrize("mode", ["LA", "RGBA", "P", "L", "I;16"])
def test_thumbnail_for_any_image_mode(client, tmp_path, mode):
    path = tmp_path / "a.png"
    Image.new(mode, (600, 400)).save(path)
    add_attachment(path, "image/png")
    response = client.get("/api/media/attachments/att/thumbnail")
    assert response.status_code == 200
    assert Image.open(BytesIO(response.content)).size == (300, 200)


def test_thumbnail_for_video_under_a_second(client, tmp_path):
    path = tmp_path / "a.mp4"
    try:
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
             "color=red:s=64x64:d=0.4", "-pix_fmt", "yuv420p", str(path)],
            check=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        pytest.skip("ffmpeg cannot make a test video")
    add_attachment(path, "video/mp4")
    assert client.get("/api/media/attachments/att/thumbnail").status_code == 200


def test_new_contact_photo_is_shown_at_once(client):
    def upload(color):
        buffer = BytesIO()
        Image.new("RGB", (4, 4), color).save(buffer, "PNG")
        return client.post(
            "/api/contacts/alex/photo", files={"file": ("a.png", buffer.getvalue(), "image/png")}
        )

    assert upload("red").status_code == 200
    first = client.get("/api/media/contacts/alex/photo")
    assert first.headers["content-type"] == "image/png"
    headers = {"If-None-Match": first.headers["etag"]}
    assert client.get("/api/media/contacts/alex/photo", headers=headers).status_code == 304
    upload("blue")
    assert client.get("/api/media/contacts/alex/photo", headers=headers).status_code == 200


def test_photo_must_be_an_image(client):
    files = {"file": ("a.png", b"not an image", "image/png")}
    assert client.post("/api/contacts/alex/photo", files=files).status_code == 400


def test_jobs_on_the_database_exclude_each_other(client):
    from viewer.api.routes import import_

    with import_.exclusive_job("vcard"):
        assert client.post("/api/import/clear").status_code == 409
        assert client.post("/api/import/start", json={}).status_code == 409
    assert client.post("/api/import/clear").status_code == 200


def test_clear_removes_write_ahead_files_of_any_database_name(client, tmp_path):
    close_pool()
    init_database(tmp_path / "archive.sqlite")
    init_pool(max_size=4)
    with get_transaction() as conn:
        conn.execute("INSERT INTO contacts (id, display_name) VALUES ('x', 'X')")
    assert client.post("/api/import/clear").json()["contacts_deleted"] == 1
    assert client.get("/api/stats").json()["total_contacts"] == 0


# --- Settings on a new database ---


def test_reading_settings_does_not_create_them(client):
    """The app reads settings several times at once on first load.

    When each read created the missing row, two could collide and one failed.
    """
    response = client.get("/api/settings")

    assert response.status_code == 200
    assert response.json()["theme"] == "system"
    with get_transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM user_settings").fetchone()[0] == 0


def test_settings_are_saved_on_a_new_database(client):
    """Saving creates the settings, and keeps the defaults of the others."""
    response = client.patch("/api/settings", json={"theme": "dark"})

    assert response.status_code == 200
    saved = client.get("/api/settings").json()
    assert saved["theme"] == "dark"
    assert saved["message_count_filter"] == "both"
