"""The settings for Immich on the page, with the fake Immich."""

import json
import logging
import os
import stat

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.helpers.fake_immich import KEY, FakeImmich
from viewer import auth, serve
from viewer.api.routes import immich as routes
from viewer.api.routes import runs
from viewer.immich import (
    PERMISSIONS,
    SETTINGS_FILE,
    ImmichSettings,
    normalize_url,
    saved_variables,
)
from viewer.runs.manager import RunError, RunManager, RunsOff
from viewer.site import create_site

PASSWORD = "correct horse"
API = "/api/immich"


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    for name in list(os.environ):
        if name.startswith("IMMICH"):
            monkeypatch.delenv(name)


@pytest.fixture
def immich(tmp_path):
    with FakeImmich(tmp_path) as server:
        yield server


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def make_client(tmp_path, data):
    def make(off=None, sign_in=True):
        api = FastAPI()
        api.include_router(routes.router)
        api.add_exception_handler(RunError, runs.handle_run_error)
        api.state.immich = ImmichSettings(data, tmp_path / ".env", off)
        password = tmp_path / "password.json"
        auth.set_password(password, PASSWORD)
        client = TestClient(create_site(api, auth.Authenticator(password), tmp_path))
        if sign_in:
            client.post("/api/auth/sign-in", json={"password": PASSWORD})
        return client

    return make


@pytest.fixture
def client(make_client):
    return make_client()


def error(response):
    return response.json()["detail"]["error"]


def connect(client, immich, **changes):
    return client.put(API, json={"url": immich.url, "key": KEY, **changes})


def test_connect_and_disconnect(client, immich, data):
    before = client.get(API).json()
    assert before == {
        "enabled": True,
        "message": None,
        "configured": False,
        "url": None,
        "concurrency": 4,
        "tag_platforms": True,
        "from_environment": [],
    }
    response = connect(client, immich, url=f" {immich.url}/api/ ", key=f"{KEY}\n")
    assert response.status_code == 200, response.text
    assert response.json() == {**before, "configured": True, "url": immich.url}
    assert KEY not in response.text + client.get(API).text
    assert saved_variables(data, {}) == {
        "IMMICH_INSTANCE_URL": f"{immich.url}/api",
        "IMMICH_API_KEY": KEY,
    }
    assert not immich.writes()

    client.patch(API, json={"concurrency": 8})
    after = client.delete(API).json()
    assert after == {**before, "concurrency": 8}
    assert KEY not in (data / SETTINGS_FILE).read_text()


def test_only_the_user_can_read_the_file(client, immich, data):
    connect(client, immich)
    assert stat.S_IMODE((data / SETTINGS_FILE).stat().st_mode) == 0o600
    assert [path.name for path in data.iterdir()] == [SETTINGS_FILE]


def test_missing_permissions(client, immich, data):
    immich.permissions = [p for p in PERMISSIONS if p not in ("tag.asset", "user.read")]
    response = connect(client, immich)
    assert (response.status_code, error(response)["code"]) == (502, "IMMICH_UNAVAILABLE")
    message = "The key lacks the permissions user.read, tag.asset."
    assert error(response)["message"] == message
    assert not (data / SETTINGS_FILE).exists()
    immich.permissions = list(PERMISSIONS)
    assert connect(client, immich).status_code == 200


def test_a_version_that_does_not_tell_the_permissions(client, immich):
    immich.permissions = None
    assert "Update Immich" in error(connect(client, immich))["message"]


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "didn't accept the key"),
        (403, "user.read"),
        (404, "no clear answer"),
        (302, "redirects"),
        (503, "isn't working"),
    ],
)
def test_immich_refuses(client, immich, data, status, message):
    immich.fail = lambda method, path: status if path == "/users/me" else None
    response = connect(client, immich)
    assert message in error(response)["message"]
    assert not (data / SETTINGS_FILE).exists()


def test_a_wrong_key_is_not_shown_or_logged(client, immich, caplog):
    caplog.set_level(logging.DEBUG)
    for key in ("WRONG-KEY", "WRONG-KEY é", "WRONG-KEY\nX: y", "WRONG-KEY\x00"):
        response = connect(client, immich, key=key)
        assert response.status_code in (400, 502)
        assert "WRONG" not in response.text + caplog.text


def test_not_immich(client, immich, data):
    immich.fail = lambda method, path: 404
    assert "doesn't seem to be Immich" in error(connect(client, immich))["message"]
    assert immich.requests == [("GET", "/server/version")]  # Without the key
    response = connect(client, immich, url="http://127.0.0.1:9")
    assert "Couldn't reach Immich" in error(response)["message"]
    assert not (data / SETTINGS_FILE).exists()


@pytest.mark.parametrize(
    "changes",
    [{"url": ""}, {"url": None}, {"url": "ftp://a"}, {"url": "http://[a"}, {"key": " "}],
)
def test_bad_values(client, immich, changes):
    response = connect(client, immich, **changes)
    assert (response.status_code, error(response)["code"]) == (400, "IMMICH_INVALID")
    assert not immich.requests


def test_normalize_url():
    for url in ("immich.example.com", "https://immich.example.com/api/"):
        assert normalize_url(url) == "https://immich.example.com"
    with pytest.raises(ValueError):
        normalize_url("https://user:secret@immich.example.com")


def test_how_to_upload(client, data):
    response = client.patch(API, json={"concurrency": 2, "tag_platforms": False})
    assert (response.json()["concurrency"], response.json()["tag_platforms"]) == (2, False)
    assert client.patch(API, json={"tag_platforms": True}).json()["concurrency"] == 2
    assert saved_variables(data, {}) == {
        "IMMICH_UPLOAD_CONCURRENCY": "2",
        "IMMICH_TAG_PLATFORMS": "true",
    }
    for body in ({"concurrency": 0}, {"concurrency": 17}, {"tag_platforms": "no"}):
        assert client.patch(API, json=body).status_code == 422


class TestEnvironment:
    def test_wins(self, client, immich, data, tmp_path, monkeypatch):
        connect(client, immich)
        client.patch(API, json={"concurrency": 2, "tag_platforms": False})
        (tmp_path / ".env").write_text(
            "IMMICH_INSTANCE_URL=http://user:secret@other.example/api\n"
            "IMMICH_API_KEY=OTHER-KEY\nIMMICH_UPLOAD_CONCURRENCY=6\n"
        )
        monkeypatch.setenv("IMMICH_TAG_PLATFORMS", "true")
        response = client.get(API)
        assert response.json() == {
            "enabled": True,
            "message": None,
            "configured": True,
            "url": "other.example",
            "concurrency": 6,
            "tag_platforms": True,
            "from_environment": ["url", "key", "concurrency", "tag_platforms"],
        }
        assert "OTHER-KEY" not in response.text
        for response in (
            connect(client, immich),
            client.patch(API, json={"concurrency": 3}),
            client.patch(API, json={"tag_platforms": False}),
        ):
            assert response.status_code == 409
            assert error(response)["code"] == "SET_IN_ENVIRONMENT"

    def test_only_the_address(self, client, immich, data, monkeypatch):
        monkeypatch.setenv("IMMICH_INSTANCE_URL", f"{immich.url}/api")
        # Not the one from the page
        response = connect(client, immich, url="http://127.0.0.1:9")
        assert response.json()["configured"]
        assert response.json()["from_environment"] == ["url"]
        assert saved_variables(data, os.environ) == {"IMMICH_API_KEY": KEY}
        # The saved key doesn't go to another server
        monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://other.example")
        assert saved_variables(data, os.environ) == {}
        assert client.get(API).json()["configured"] is False

    def test_a_key_does_not_go_to_a_saved_address(
        self, client, immich, data, monkeypatch
    ):
        connect(client, immich)
        monkeypatch.setenv("IMMICH_API_KEY", "OTHER-KEY")
        assert saved_variables(data, os.environ) == {}
        assert client.get(API).json()["configured"] is False


def test_runs_get_the_settings(client, immich, data, tmp_path):
    off = RunsOff("X", "x")
    manager = RunManager(data, None, None, tmp_path / ".env", processing_off=off)
    assert not manager.immich_configured()
    connect(client, immich)
    assert manager.immich_configured()
    assert manager._log_replacements()[KEY] == "[key]"


@pytest.mark.parametrize("content", ["", "[]", "{", "\x80"])
def test_a_damaged_file(client, immich, data, content):
    data.mkdir()
    (data / SETTINGS_FILE).write_bytes(content.encode("latin-1"))
    assert client.get(API).json()["configured"] is False
    assert connect(client, immich).json()["configured"] is True
    assert json.loads((data / SETTINGS_FILE).read_text())["key"] == KEY


REQUESTS = [("GET", None), ("PUT", {"key": KEY}), ("PATCH", {}), ("DELETE", None)]


@pytest.mark.parametrize(("method", "body"), REQUESTS)
def test_needs_the_login(make_client, method, body):
    response = make_client(sign_in=False).request(method, API, json=body)
    assert response.status_code == 401


def test_other_websites_cannot_change_it(client, immich):
    headers = {"Origin": "https://evil.example"}
    body = {"url": immich.url, "key": KEY}
    assert client.put(API, json=body, headers=headers).status_code == 403
    assert not immich.requests


def test_off_without_a_password(make_client, immich, data, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://private.example")
    client = make_client(serve._set_up_immich(data, login=False).off)
    status = client.get(API).json()
    assert (status["enabled"], set(status)) == (False, {"enabled", "message"})
    for method, body in REQUESTS[1:]:
        response = client.request(method, API, json=body)
        assert (response.status_code, error(response)["code"]) == (503, "LOGIN_OFF")
    assert serve._set_up_immich(data, login=True).off is None


def test_deleting_all_data_deletes_the_key(immich, tmp_path, monkeypatch):
    import viewer.db.connection as connection
    from viewer.api.server import app
    from viewer.db import init_database

    monkeypatch.setattr(connection, "_DATABASE_PATH", None)
    monkeypatch.setattr(connection, "_pool", None)
    monkeypatch.setenv("IMPORT_ROOT", str(tmp_path))
    data = tmp_path / "data"
    init_database(data / "messages.db")
    settings = ImmichSettings(data, tmp_path / ".env")
    settings.connect(immich.url, KEY)
    monkeypatch.setattr(app.state, "immich", settings, raising=False)
    response = TestClient(app).post("/api/import/clear")
    assert response.status_code == 200, response.text
    assert not (data / SETTINGS_FILE).exists()
