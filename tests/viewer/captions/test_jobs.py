"""Tests for writing contact names from the page: real processes and the fake Immich."""

import os
import signal
import stat
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from common.upload.new_files import open_memory
from common.upload.immich_api import ImmichAPIClient
from tests.helpers.fake_immich import KEY
from viewer import auth, serve
from viewer.api.routes import captions, runs
from viewer.captions import status as states
from viewer.captions.jobs import CaptionJobs
from viewer.db import get_connection
from viewer.immich import ImmichSettings
from viewer.runs.manager import RunError
from viewer.site import create_site

from .test_command import ORIGINAL, PHONE, caption, renamed, setup  # noqa: F401

PASSWORD = "correct horse"
URL = "/api/captions"


@pytest.fixture
def jobs(setup, tmp_path):  # noqa: F811
    jobs = CaptionJobs(setup.data, tmp_path)
    yield jobs
    if jobs._child and jobs._child.poll() is None:
        jobs._child.kill()
        jobs._child.wait()


@pytest.fixture
def make_client(tmp_path):
    def make(state=None, sign_in=True):
        api = FastAPI()
        api.include_router(captions.router)
        api.add_exception_handler(RunError, runs.handle_run_error)
        if state is not None:
            api.state.captions = state
        password = tmp_path / "password.json"
        auth.set_password(password, PASSWORD)
        client = TestClient(create_site(api, auth.Authenticator(password), tmp_path))
        if sign_in:
            client.post("/api/auth/sign-in", json={"password": PASSWORD})
        return client

    return make


@pytest.fixture
def client(make_client, jobs):
    return make_client(jobs)


def wait(jobs, *wanted, seconds=30):
    """Wait for a state, or for the end."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        job = jobs.current()
        if job["state"] in (wanted or ("finished", "failed", "cancelled")):
            return job
        time.sleep(0.05)
    raise AssertionError(f"Still {jobs.current()}")


def do(client, jobs, action, **options):
    response = client.post(URL, json={"action": action, **options})
    assert response.status_code == 201, response.text
    job = wait(jobs)
    assert job["id"] == response.json()["job"]["id"]
    return job


def code(response):
    return response.json()["detail"]["error"]["code"]


def test_preview_apply_and_undo(setup, client, jobs):  # noqa: F811
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    setup.photo('Source: iMessage/a\n  - Riley in "Trip"')
    before = client.get(URL).json()
    assert (before["enabled"], before["immich_configured"]) == (True, True)
    assert (before["renamed"], before["job"]) == (0, None)

    job = do(client, jobs, "preview")
    assert (job["state"], job["action"], job["changed"]) == ("finished", "preview", 0)
    assert job["counts"]["changes"] == job["counts"]["unknown"] == 1
    assert caption(photo) == ORIGINAL and setup.immich.writes() == []
    assert client.get(f"{URL}/names").json() == {
        "renames": [
            {
                "text": PHONE,
                "name": "Jordan Blake",
                "captions": 1,
                "before": ORIGINAL,
                "after": renamed("Jordan Blake"),
            }
        ],
        "unclear": [],
        "unknown": ["Riley"],
    }

    assert do(client, jobs, "apply")["changed"] == 1
    assert caption(photo) == renamed("Jordan Blake")
    assert client.get(URL).json()["renamed"] == 1

    assert do(client, jobs, "undo")["changed"] == 1
    assert caption(photo) == ORIGINAL
    assert client.get(URL).json()["renamed"] == 0


def test_match_names(setup, client, jobs):  # noqa: F811
    text = 'Source: Google/alex/chat\n  - Sam in "Work"'
    setup.contact("Sam Rivera", ("google_chat", "email", "sam@example.com", "Sam"))
    photo = setup.photo(text, "Google/alex/chat")
    assert do(client, jobs, "apply")["match_names"] is False
    assert caption(photo) == text
    assert do(client, jobs, "apply", match_names=True)["match_names"] is True
    assert caption(photo) == text.replace("Sam", "Sam Rivera")


def test_status_has_nothing_private(setup, client, jobs):  # noqa: F811
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    setup.photo(ORIGINAL)
    do(client, jobs, "preview")
    texts = [client.get(URL).text, (setup.data / states.STATUS_FILE).read_text()]
    for text in texts:
        assert not any(t in text for t in (PHONE, "Jordan", KEY, str(setup.data)))
    for path in setup.data.glob("caption*"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path.name


def slow_immich(setup, photos):  # noqa: F811
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    result = [setup.photo(ORIGINAL) for _ in range(photos)]

    def slow(method, path):
        if method == "PUT":
            time.sleep(0.1)

    setup.immich.fail = slow
    return result


def test_cancel_then_do_the_rest(setup, client, jobs):  # noqa: F811
    photos = slow_immich(setup, 60)
    client.post(URL, json={"action": "apply"})
    wait(jobs, "running")
    end = time.monotonic() + 20
    while jobs.current()["changed"] < 2 and time.monotonic() < end:
        time.sleep(0.05)
    assert code(client.post(URL, json={"action": "preview"})) == "ALREADY_RUNNING"
    assert setup.run() == 1  # Neither on the command line

    assert client.post(f"{URL}/cancel").status_code == 200
    assert wait(jobs)["state"] == "cancelled"
    assert code(client.post(f"{URL}/cancel")) == "NOT_RUNNING"
    names = [p for p in photos if caption(p) == renamed("Jordan Blake")]
    assert 2 <= len(names) < len(photos)

    setup.immich.fail = lambda method, path: None
    assert do(client, jobs, "apply")["state"] == "finished"
    assert all(caption(p) == renamed("Jordan Blake") for p in photos)
    do(client, jobs, "undo")
    assert all(caption(p) == ORIGINAL for p in photos)


def test_another_site_process_can_follow_and_stop_it(  # noqa: F811
    setup, client, jobs, tmp_path
):
    slow_immich(setup, 60)
    client.post(URL, json={"action": "apply"})
    wait(jobs, "running")
    restarted = CaptionJobs(setup.data, tmp_path)
    assert restarted.current()["state"] == "running"
    with pytest.raises(RunError):
        restarted.start("preview")
    restarted.cancel()
    assert wait(restarted)["state"] == "cancelled"


def test_killed(setup, client, jobs):  # noqa: F811
    slow_immich(setup, 60)
    client.post(URL, json={"action": "apply"})
    wait(jobs, "running")
    os.kill(jobs._child.pid, signal.SIGKILL)
    job = wait(jobs)
    assert (job["state"], job["reason"]) == ("failed", "stopped_unexpectedly")
    assert job["message"]


def test_waits_for_an_upload(setup, client, jobs):  # noqa: F811
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    memory = open_memory(ImmichAPIClient(setup.immich.url, KEY), setup.immich.url)
    with memory.exclusive():
        client.post(URL, json={"action": "apply"})
        wait(jobs, "waiting")
        assert caption(photo) == ORIGINAL
    assert wait(jobs)["state"] == "finished"
    assert caption(photo) == renamed("Jordan Blake")
    memory.close()


@pytest.mark.parametrize(
    ("status", "reason"), [(403, "immich_refused"), (500, "immich_unavailable")]
)
def test_immich_fails(setup, client, jobs, status, reason):  # noqa: F811
    setup.immich.fail = lambda method, path: status
    job = do(client, jobs, "preview")
    assert (job["state"], job["reason"]) == ("failed", reason)
    assert job["message"]


def test_does_not_start(client, jobs, monkeypatch):
    monkeypatch.setattr("viewer.captions.jobs.REPO_ROOT", jobs._data / "nothing")
    client.post(URL, json={"action": "preview"})
    assert wait(jobs)["reason"] == "did_not_start"


def test_immich_not_configured(client, jobs, monkeypatch):
    monkeypatch.delenv("IMMICH_API_KEY")
    assert client.get(URL).json()["immich_configured"] is False
    response = client.post(URL, json={"action": "preview"})
    assert code(response) == "IMMICH_NOT_CONFIGURED"


def test_with_the_settings_of_the_page(
    setup, client, jobs, tmp_path, monkeypatch  # noqa: F811
):
    monkeypatch.delenv("IMMICH_INSTANCE_URL")
    monkeypatch.delenv("IMMICH_API_KEY")
    ImmichSettings(setup.data, tmp_path / ".env").connect(setup.immich.url, KEY)
    assert client.get(URL).json()["immich_configured"] is True
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    photo = setup.photo(ORIGINAL)
    assert do(client, jobs, "apply")["state"] == "finished"
    assert caption(photo) == renamed("Jordan Blake")


def test_not_during_an_import(setup, client, jobs):  # noqa: F811
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO import_log (id, started_at, status) "
            "VALUES ('a', '2024-01-01', 'running')"
        )
        conn.commit()
    response = client.post(URL, json={"action": "apply"})
    assert code(response) == "IMPORT_RUNNING"


REQUESTS = [
    ("GET", URL),
    ("POST", URL),
    ("POST", f"{URL}/cancel"),
    ("GET", f"{URL}/names"),
]


@pytest.mark.parametrize(("method", "path"), REQUESTS)
def test_needs_the_login(make_client, jobs, method, path):
    client = make_client(jobs, sign_in=False)
    response = client.request(method, path, json={"action": "apply"})
    assert response.status_code == 401
    assert jobs.current() is None


def test_other_websites_and_unknown_actions(client, jobs):
    evil = {"Origin": "https://evil.example"}
    response = client.post(URL, json={"action": "apply"}, headers=evil)
    assert response.status_code == 403
    for body in ({}, {"action": "delete"}, {"action": "apply", "data": "/"}):
        assert client.post(URL, json=body).status_code == 422
    assert jobs.current() is None


def test_off_without_a_password(make_client, tmp_path):
    client = make_client(serve._set_up_captions(tmp_path, login=False))
    status = client.get(URL).json()
    assert status["enabled"] is False and "password" in status["message"]
    assert code(client.post(URL, json={"action": "apply"})) == "LOGIN_OFF"
    assert make_client().get(URL).json()["enabled"] is False


def test_command_line_shows_up_in_the_site(setup, jobs):  # noqa: F811
    setup.contact("Jordan Blake", ("imessage", "phone", PHONE))
    setup.photo(ORIGINAL)
    assert setup.run() == 0
    job = jobs.current()
    assert (job["action"], job["counts"]["changes"]) == ("preview", 1)
    assert jobs.names()["renames"][0]["before"] == ORIGINAL


def test_lists_only_names_that_are_new(setup, jobs):  # noqa: F811
    other = "+14045550199"
    text = f'{ORIGINAL}\n  - {other} in "DM with {other}"'
    contact = setup.contact("Jordan", ("imessage", "phone", PHONE))
    photos = [setup.photo(text), setup.photo(text)]

    def names():
        return [(r["text"], r["name"], r["captions"]) for r in jobs.names()["renames"]]

    setup.run("--apply")
    assert names() == [(PHONE, "Jordan", 2)]
    setup.contact("Sam Rivera", ("imessage", "phone", other))
    setup.run("--apply")
    assert names() == [(other, "Sam Rivera", 2)]
    setup.rename(contact, "Alexandra")
    setup.run("--apply")
    assert names() == [(PHONE, "Alexandra", 2)]
    setup.run()
    assert names() == []
    assert "Alexandra" in caption(photos[0]) and "Sam Rivera" in caption(photos[0])
