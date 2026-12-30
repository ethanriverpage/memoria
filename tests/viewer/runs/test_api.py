"""The endpoints for runs, behind the login."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from viewer import auth, serve
from viewer.api.routes import runs
from viewer.runs.manager import RunError
from viewer.site import create_site

from .conftest import wait_until_over

PASSWORD = "correct horse"


@pytest.fixture
def make_client(tmp_path):
    def make(state=None, sign_in=True):
        api = FastAPI()
        api.include_router(runs.router)
        api.add_exception_handler(RunError, runs.handle_run_error)
        if state is not None:
            api.state.runs = state
        password = tmp_path / "password.json"
        auth.set_password(password, PASSWORD)
        client = TestClient(create_site(api, auth.Authenticator(password), tmp_path))
        if sign_in:
            client.post("/api/auth/sign-in", json={"password": PASSWORD})
        return client

    return make


@pytest.fixture
def client(make_client, manager):
    return make_client(manager)


def code(response):
    return response.json()["detail"]["error"]["code"]


REQUESTS = [
    ("GET", "/api/runs/status"),
    ("GET", "/api/runs/exports"),
    ("GET", "/api/runs"),
    ("POST", "/api/runs"),
    ("GET", "/api/runs/run_0123456789ab"),
    ("POST", "/api/runs/run_0123456789ab/cancel"),
    ("POST", "/api/runs/run_0123456789ab/upload-again"),
    ("POST", "/api/runs/run_0123456789ab/check"),
    ("POST", "/api/runs/run_0123456789ab/check/cancel"),
    ("POST", "/api/runs/run_0123456789ab/copies"),
    ("POST", "/api/runs/run_0123456789ab/copies/move"),
    ("POST", "/api/runs/run_0123456789ab/copies/cancel"),
    ("GET", "/api/runs/run_0123456789ab/events"),
    ("GET", "/api/runs/run_0123456789ab/problems"),
    ("GET", "/api/runs/run_0123456789ab/problems/files?reason=x"),
    ("GET", "/api/runs/run_0123456789ab/check/files?kind=missing"),
    ("GET", "/api/runs/run_0123456789ab/log"),
    ("GET", "/api/runs/run_0123456789ab/overlays"),
    ("GET", "/api/runs/run_0123456789ab/overlays/0123456789abcdef/videos/0"),
    ("GET", "/api/runs/run_0123456789ab/overlays/0123456789abcdef/overlays/0"),
    ("POST", "/api/runs/run_0123456789ab/overlays/0123456789abcdef"),
    ("GET", "/api/runs/older/overlays"),
    ("GET", "/api/runs/older/overlays/0123456789abcdef/videos/0"),
    ("POST", "/api/runs/older/overlays/0123456789abcdef"),
]


@pytest.mark.parametrize(("method", "path"), REQUESTS)
def test_needs_the_login(make_client, manager, method, path):
    response = make_client(manager, sign_in=False).request(
        method, path, json={"exports": ["a"]}
    )
    assert response.status_code == 401


def test_other_websites_cannot_start_a_run(client, folders):
    folders.export("a")
    response = client.post(
        "/api/runs", json={"exports": ["a"]}, headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403
    assert client.get("/api/runs").json() == {"runs": []}


def test_a_run_from_start_to_end(client, manager, folders):
    folders.export("a")
    exports = client.get("/api/runs/exports").json()["exports"]
    assert exports == [
        {
            "name": "a",
            "processors": [],
            "albums": [],
            "can_process": False,
            "last_run": None,
            "messages": None,
            "is_checking": False,
        }
    ]
    assert client.get("/api/runs/exports?wait=false").json()["exports"] == exports
    response = client.post("/api/runs", json={"exports": ["a"]})
    assert response.status_code == 201
    run = response.json()
    assert run["upload"] is False
    wait_until_over(manager, run)
    url = f"/api/runs/{run['id']}"
    assert client.get(url).json()["state"] == "succeeded"
    page = client.get(f"{url}/events", params={"limit": 1}).json()
    assert [e["type"] for e in page["events"]] == ["run_started"]
    page = client.get(f"{url}/events", params={"since": page["next"]}).json()
    assert (page["events"][-1]["type"], page["finished"]) == ("run_finished", True)
    assert client.get(f"{url}/problems").json() == {"total": 0, "problems": []}
    assert code(client.post(f"{url}/cancel")) == "RUN_IS_OVER"
    exports = client.get("/api/runs/exports").json()["exports"]
    assert exports[0]["last_run"]["id"] == run["id"]
    text = client.get(url).text + client.get("/api/runs").text
    assert str(folders.exports.parent) not in text  # No paths


@pytest.mark.parametrize("name", ["../secret", "/etc", "a/..", "..", "", "link"])
def test_exports_outside_the_folder(client, folders, name):
    (folders.exports.parent / "secret").mkdir()
    (folders.exports / "link").symlink_to(folders.exports.parent / "secret")
    folders.export("a")
    response = client.post("/api/runs", json={"exports": ["a", name]})
    assert (response.status_code, code(response)) == (404, "EXPORT_NOT_FOUND")
    assert client.get("/api/runs").json() == {"runs": []}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"exports": "a"},
        {"exports": []},
        {"exports": [1]},
        {"exports": ["a"], "upload": "yes"},
        {"exports": ["a"], "parallel": True},
        {"exports": ["a"], "output": "/tmp"},
    ],
)
def test_bad_requests(client, folders, body):
    folders.export("a")
    assert client.post("/api/runs", json=body).status_code == 422


@pytest.mark.parametrize("id", ["run_0123456789ab", "nope", "..%2f..", "run_x"])
def test_unknown_run(client, id):
    for path in ("", "/events", "/problems", *(f"/{name}" for name in NAMES)):
        assert client.get(f"/api/runs/{id}{path}").status_code in (404, 422)
    assert client.post(f"/api/runs/{id}/cancel").status_code in (404, 422)
    response = client.post(f"/api/runs/{id}/upload-again")
    assert response.status_code in (404, 409, 422)


def test_upload_needs_immich(client, folders, monkeypatch):
    folders.export("a")
    assert client.get("/api/runs/status").json()["immich_configured"] is False
    response = client.post("/api/runs", json={"exports": ["a"], "upload": True})
    assert (response.status_code, code(response)) == (409, "IMMICH_NOT_CONFIGURED")
    monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://immich.invalid")
    monkeypatch.setenv("IMMICH_API_KEY", "FAKE-SECRET-KEY")
    status = client.get("/api/runs/status")
    assert status.json().pop("free_space") > 0
    assert {k: v for k, v in status.json().items() if k != "free_space"} == {
        "enabled": True,
        "reason": None,
        "message": None,
        "immich_configured": True,
        "messages": {"enabled": False, "active": False, "version": None},
    }


def test_upload_again(client, manager, folders, monkeypatch):
    monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://immich.invalid")
    monkeypatch.setenv("IMMICH_API_KEY", "FAKE-SECRET-KEY")
    folders.export("a", "upload-fails")
    run = client.post("/api/runs", json={"exports": ["a"], "upload": True}).json()
    wait_until_over(manager, run)
    url = f"/api/runs/{run['id']}"
    response = client.post(f"{url}/upload-again")
    assert (response.status_code, response.json()["upload_of"]) == (201, run["id"])
    wait_until_over(manager, response.json())
    text = client.get(url).text + client.get(f"/api/runs/{response.json()['id']}").text
    assert "FAKE-SECRET-KEY" not in text
    assert str(folders.output) not in text


def test_exports_folder_is_disconnected(client, manager, folders):
    run = client.post("/api/runs", json={"exports": [folders.export("a")]}).json()
    wait_until_over(manager, run)
    folders.exports.rename(folders.exports.parent / "away")
    assert code(client.get("/api/runs/exports")) == "EXPORTS_MISSING"
    assert code(client.post("/api/runs", json={"exports": ["a"]})) == "EXPORTS_MISSING"
    assert client.get(f"/api/runs/{run['id']}").status_code == 200


NAMES = ("problems/files?reason=x", "check/files?kind=missing", "log")


def test_log_without_messages_paths_and_keys(client, manager, folders, monkeypatch):
    monkeypatch.setenv("IMMICH_API_KEY", "FAKE-SECRET-KEY")
    run = client.post("/api/runs", json={"exports": [folders.export("a", "logs")]}).json()
    assert wait_until_over(manager, run)["has_log"]
    response = client.get(f"/api/runs/{run['id']}/log")
    assert response.headers["content-type"].startswith("text/plain")
    assert "attachment" in response.headers["content-disposition"]
    assert response.text.splitlines() == [
        "10:00:00 - x.y - INFO - Export [exports]/a to [key]",
        "10:00:01 - x.y - ERROR - ffmpeg failed",
        "         [2 more lines left out]",
        "10:00:02 - x.y - DEBUG - Pass 3 command: [left out]",
    ]


def test_run_without_a_log(client, manager, folders):
    run = client.post("/api/runs", json={"exports": [folders.export("a")]}).json()
    assert not wait_until_over(manager, run)["has_log"]
    response = client.get(f"/api/runs/{run['id']}/log")
    assert (response.status_code, code(response)) == (404, "NO_LOG")


def test_files_of_problems(client, manager, folders):
    run = client.post("/api/runs", json={"exports": [folders.export("a", "set-aside")]})
    run = wait_until_over(manager, run.json())
    url = f"/api/runs/{run['id']}/problems"
    reason = client.get(url).json()["problems"][0]["reason"]
    answer = client.get(f"{url}/files", params={"reason": reason}).json()
    assert answer == {"total": 1, "files": ["a"], "unnamed": 0}
    answer = client.get(f"{url}/files", params={"reason": reason, "offset": 1}).json()
    assert (answer["total"], answer["files"]) == (1, [])
    assert client.get(f"{url}/files", params={"reason": "?"}).json()["total"] == 0


def test_names_need_a_password(make_client, make_manager, folders):
    manager = make_manager(show_names=False)
    client = make_client(manager)
    run = client.post("/api/runs", json={"exports": [folders.export("a", "logs")]})
    run = wait_until_over(manager, run.json())
    assert list((folders.data / "runs" / run["id"] / "logs").iterdir())
    assert (run["shows_files"], run["has_log"]) == (False, False)
    for path in NAMES:
        response = client.get(f"/api/runs/{run['id']}/{path}")
        assert (response.status_code, code(response)) == (403, "LOGIN_OFF")


@pytest.mark.parametrize("login", [True, False])
def test_the_site_only_shows_names_with_a_password(folders, login):
    args = (folders.data, folders.exports, folders.output, login, folders.exports)
    assert serve._set_up_runs(*args)._show_names is login


class TestOff:
    @pytest.mark.parametrize(
        ("exports", "output", "login", "reason"),
        [
            (False, False, True, "NOT_SET_UP"),
            (True, False, True, "NOT_SET_UP"),
            (False, True, True, "NOT_SET_UP"),
            (True, True, False, "LOGIN_OFF"),
        ],
    )
    def test_says_why(
        self, make_client, folders, database, exports, output, login, reason
    ):
        state = serve._set_up_runs(
            folders.data,
            folders.exports if exports else None,
            folders.output if output else None,
            login,
            folders.exports,
        )
        client = make_client(state)
        folders.export("a")
        state.start()
        try:
            status = client.get("/api/runs/status").json()
            assert (status["enabled"], status["reason"]) == (False, reason)
            assert status["message"]
            # Messages can still be added, and what was done stays visible
            assert status["messages"]["enabled"]
            assert client.get("/api/runs/exports").status_code == 200
            assert client.get("/api/runs").json() == {"runs": []}
            for path in ("", "/run_0123456789ab/upload-again", "/run_0123456789ab/check"):
                response = client.post(f"/api/runs{path}", json={"exports": ["a"]})
                assert (response.status_code, code(response)) == (503, reason)
        finally:
            state.stop()

    def test_without_memoria_serve(self, make_client):
        client = make_client()
        assert client.get("/api/runs/status").json()["reason"] == "NOT_AVAILABLE"

    @pytest.mark.parametrize("output", ["exports", "exports/out", "."])
    def test_overlapping_folders(self, folders, capsys, output):
        auth.set_password(folders.data / "password.json", PASSWORD)
        root = folders.exports.parent
        args = ["--data", str(folders.data), "--run-exports", str(folders.exports)]
        assert serve.main([*args, "--run-output", str(root / output)]) == 1
        assert "separate folders" in capsys.readouterr().err

    @pytest.mark.parametrize("older", ["exports/a", "output", "output/run", "."])
    def test_older_output_is_separate(self, folders, capsys, older):
        auth.set_password(folders.data / "password.json", PASSWORD)
        args = ["--data", str(folders.data), "--run-exports", str(folders.exports)]
        args += ["--run-output", str(folders.output)]
        path = folders.exports.parent / older
        assert serve.main([*args, "--older-output", str(path)]) == 1
        assert "separate folders" in capsys.readouterr().err

    def test_older_output_needs_a_password(self, folders, tmp_path):
        args = (folders.data, None, None)
        for login, expected in ((True, tmp_path.resolve()), (False, None)):
            state = serve._set_up_runs(*args, login, folders.exports, tmp_path)
            assert state._older_output == expected


def test_answers_are_json(client, folders):
    folders.export('odd "name" <b>')
    names = [e["name"] for e in client.get("/api/runs/exports").json()["exports"]]
    assert names == ['odd "name" <b>']
    assert json.dumps(names)
