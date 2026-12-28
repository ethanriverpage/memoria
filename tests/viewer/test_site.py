"""Tests for the login and the pages of memoria serve."""

import os
import stat

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from viewer import auth, serve
from viewer.site import create_site

PASSWORD = "correct horse"


@pytest.fixture
def password_file(tmp_path):
    path = tmp_path / "data" / "password.json"
    auth.set_password(path, PASSWORD)
    return path


@pytest.fixture
def make_client(tmp_path, password_file):
    api = FastAPI()

    @api.get("/health")
    def health():
        return {"status": "healthy"}

    @api.get("/api/stats")
    @api.post("/api/import/clear")
    def private():
        return {"private": True}

    pages = tmp_path / "dist"
    (pages / "assets").mkdir(parents=True)
    (pages / "index.html").write_text("<title>memoria</title>")
    (pages / "assets" / "app.js").write_text("1")

    def make(login=True, **kwargs):
        authenticator = auth.Authenticator(password_file) if login else None
        return TestClient(create_site(api, authenticator, pages), **kwargs)

    return make


@pytest.fixture
def client(make_client):
    return make_client()


def sign_in(client, password=PASSWORD, **kwargs):
    return client.post("/api/auth/sign-in", json={"password": password}, **kwargs)


class TestLogin:
    def test_api_needs_the_password(self, client):
        assert client.get("/api/stats").status_code == 401
        assert client.post("/api/import/clear").status_code == 401
        assert sign_in(client).status_code == 200
        assert client.get("/api/stats").json() == {"private": True}

    @pytest.mark.parametrize(
        "path", ["//api/stats", "/API/stats", "/api/auth/../stats", "/%61pi/stats"]
    )
    def test_other_spellings_do_not_get_past_the_login(self, client, path):
        response = client.get(path)
        assert "private" not in response.text

    @pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/anything"])
    def test_everything_else_needs_the_password_too(self, client, path):
        assert client.get(path).status_code == 401

    def test_pages_and_health_are_open(self, client):
        assert "memoria" in client.get("/").text
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/health").json() == {"status": "healthy"}

    def test_wrong_password(self, client):
        assert sign_in(client, "wrong").status_code == 403
        assert client.get("/api/stats").status_code == 401

    def test_sign_out(self, client):
        sign_in(client)
        client.post("/api/auth/sign-out")
        assert client.get("/api/stats").status_code == 401

    def test_status(self, client, make_client):
        assert client.get("/api/auth/status").json() == {
            "login_required": True,
            "signed_in": False,
        }
        assert make_client(login=False).get("/api/auth/status").json() == {
            "login_required": False,
            "signed_in": True,
        }

    def test_without_login_the_api_is_open(self, make_client):
        assert make_client(login=False).get("/api/stats").status_code == 200

    def test_cookie_flags(self, client):
        cookie = sign_in(client).headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        assert "secure" not in cookie
        cookie = sign_in(client, headers={"X-Forwarded-Proto": "https"}).headers[
            "set-cookie"
        ]
        assert "secure" in cookie.lower()

    def test_other_websites_cannot_change_anything(self, client):
        sign_in(client)
        clear = "/api/import/clear"
        foreign = client.post(clear, headers={"Origin": "https://evil.example"})
        assert foreign.status_code == 403
        assert client.post(clear, headers={"Origin": "null"}).status_code == 403
        own = client.post(clear, headers={"Origin": "http://testserver:3000"})
        assert own.status_code == 200


class TestAuthenticator:
    def test_guessing_is_paused(self, password_file):
        now = [1000.0]
        login = auth.Authenticator(password_file, clock=lambda: now[0])
        for _ in range(auth.MAX_FAILURES):
            assert login.sign_in("wrong") is None
        with pytest.raises(auth.TooManyAttempts):
            login.sign_in(PASSWORD)
        now[0] += auth.FAILURE_WINDOW_SECONDS
        assert login.sign_in(PASSWORD)

    def test_sessions_expire(self, password_file):
        now = [1000.0]
        login = auth.Authenticator(password_file, clock=lambda: now[0])
        token = login.sign_in(PASSWORD)
        assert login.is_valid(token)
        now[0] += auth.SESSION_SECONDS
        assert not login.is_valid(token)

    @pytest.mark.parametrize("token", [None, "", ".", "9999999999.x", "9999999999", "é.é"])
    def test_forged_sessions(self, password_file, token):
        assert not auth.Authenticator(password_file).is_valid(token)

    def test_changed_expiry_is_rejected(self, password_file):
        login = auth.Authenticator(password_file)
        signature = login.sign_in(PASSWORD).partition(".")[2]
        assert not login.is_valid(f"9999999999.{signature}")

    def test_new_password_signs_everyone_out(self, password_file):
        token = auth.Authenticator(password_file).sign_in(PASSWORD)
        auth.set_password(password_file, PASSWORD)
        assert not auth.Authenticator(password_file).is_valid(token)

    def test_password_file(self, password_file):
        assert stat.S_IMODE(password_file.stat().st_mode) == 0o600
        assert PASSWORD not in password_file.read_text()
        with pytest.raises(ValueError):
            auth.set_password(password_file, "short")


class TestServe:
    def test_refuses_to_start_without_a_password(self, tmp_path, capsys):
        assert serve.main(["--data", str(tmp_path)]) == 1
        assert "--set-password" in capsys.readouterr().err

    def test_set_password(self, tmp_path, monkeypatch):
        monkeypatch.setattr(serve.getpass, "getpass", lambda prompt: PASSWORD)
        assert serve.main(["--data", str(tmp_path), "--set-password"]) == 0
        assert auth.Authenticator(tmp_path / "password.json").sign_in(PASSWORD)

    @pytest.mark.parametrize(
        "options, folder",
        [
            ([], "data/import"),
            (["--run-exports", "runs"], "runs"),
            (["--run-exports", "runs", "--exports", "sorted"], "sorted"),
        ],
    )
    def test_folder_for_imports(self, tmp_path, monkeypatch, options, folder):
        import uvicorn

        monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: None)
        monkeypatch.setenv("IMPORT_ROOT", "")
        monkeypatch.setenv("DATABASE_PATH", ":memory:")
        monkeypatch.chdir(tmp_path)
        command = ["--data", str(tmp_path / "data"), "--no-login", *options]
        assert serve.main(command) == 0
        assert os.environ["IMPORT_ROOT"] == str((tmp_path / folder).resolve())
