"""memoria runs, with a real site."""

import shutil
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI

from tests.helpers.sample_exports import SAMPLES
from viewer import auth
from viewer.api.routes import runs
from viewer.runs import command
from viewer.runs.manager import RunError
from viewer.site import create_site

from .conftest import wait_for, wait_until_over, wait_until_working

PASSWORD = "correct horse"


@pytest.fixture
def make_site(manager, folders):
    servers = []

    def make(login=True):
        api = FastAPI()
        api.include_router(runs.router)
        api.add_exception_handler(RunError, runs.handle_run_error)
        api.state.runs = manager
        password = folders.data / "password.json"
        if login:
            auth.set_password(password, PASSWORD)
        site = create_site(api, auth.Authenticator(password) if login else None)
        config = uvicorn.Config(site, port=0, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        servers.append((server, thread))
        wait_for(lambda: server.started)
        port = server.servers[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    yield make
    for server, thread in servers:
        server.should_exit = True
        thread.join(10)


@pytest.fixture(autouse=True)
def no_prompt(monkeypatch):
    def fail(prompt):
        raise AssertionError("Asked for the password")

    monkeypatch.setattr(command.getpass, "getpass", fail)
    monkeypatch.setattr(command, "_POLL_SECONDS", 0.02)


@pytest.fixture
def call(make_site, folders, capsys):
    url = make_site()

    def call(*args):
        code = command.main([*args, "--url", url, "--data", str(folders.data)])
        return code, capsys.readouterr()

    call.url = url
    return call


def test_start_and_follow(call, folders, manager):
    folders.export("a")
    folders.export("b")
    code, shown = call("start", "a", "b", "--follow")
    assert code == 0, shown
    assert shown.out.count("Processed") == 2
    assert [run["exports"] for run in manager.recent(9)] == [["b"], ["a"]]
    code, shown = call("list", "--limit", "1")
    assert (code, len(shown.out.splitlines())) == (0, 1)
    assert "b: Processed" in shown.out
    code, shown = call()
    assert len(shown.out.splitlines()) == 2


def test_cancel(call, folders, manager):
    folders.export("a", "slow")
    folders.export("b")
    assert call("start", "a", "b")[0] == 0
    second, first = manager.recent(2)
    wait_until_working(manager, first)
    assert "Cancelled" in call("cancel", second["id"])[1].out
    assert "being stopped" in call("cancel", first["id"])[1].out
    assert wait_until_over(manager, first)["state"] == "cancelled"
    code, shown = call("cancel", first["id"])
    assert (code, shown.err.strip()) == (1, "This run is already over.")
    code, shown = call("follow", first["id"])
    assert code == 1 and "Cancelled" in shown.out


def test_ctrl_c_leaves_the_run_alone(call, folders, manager, monkeypatch):
    folders.export("a", "slow")

    def stop(seconds):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(command, "time", type("Time", (), {"sleep": stop}))
        code, shown = call("start", "a", "--follow")
    assert code == 130 and "goes on" in shown.out
    assert manager.recent(1)[0]["state"] in ("queued", "running")


def test_exports(call, folders):
    shutil.copytree(SAMPLES / "imessage-mac-20251202", folders.exports / "a")
    folders.export("b")
    assert call("exports")[1].out.splitlines() == [
        "a: Not processed",
        "b: Nothing to process",
    ]


def test_errors(call):
    code, shown = call("start", "nothing")
    assert code == 1 and shown.err.startswith("nothing: There is no export")
    assert "Immich isn't set up" in call("start", "x", "--upload")[1].err
    assert "no such run" in call("follow", "run_0123456789ab")[1].err
    assert "not the ID" in call("cancel", "../exports")[1].err
    assert "unexpected answer (422)" in call("cancel", "x")[1].err


@pytest.mark.parametrize("option", [["--no-process"], ["--no-process", "--upload"]])
def test_wrong_options(option):
    with pytest.raises(SystemExit):
        command.main(["start", "a", *option])


def test_asks_for_the_password(make_site, tmp_path, monkeypatch, capsys):
    arguments = ["--url", make_site(), "--data", str(tmp_path / "other")]
    monkeypatch.setattr(command.getpass, "getpass", lambda prompt: PASSWORD)
    assert command.main(arguments) == 0
    # The data folder of another site
    auth.set_password(tmp_path / "other/password.json", "something else")
    assert command.main(arguments) == 0
    assert capsys.readouterr().out.count("No runs yet") == 2
    monkeypatch.setattr(command.getpass, "getpass", lambda prompt: "wrong")
    assert command.main(arguments) == 1
    assert "isn't right" in capsys.readouterr().err


def test_session_is_only_for_this_computer(folders, monkeypatch):
    auth.set_password(folders.data / "password.json", PASSWORD)
    site = command.Site("http://example.org", folders.data)
    sent = []

    def send(method, path, body=None, timeout=0):
        sent.append((path, body, len(site._session.cookies)))
        raise command.NoAnswer

    monkeypatch.setattr(site, "_send", send)
    monkeypatch.setattr(command.getpass, "getpass", lambda prompt: "typed")
    with pytest.raises(command.NoAnswer):
        site._sign_in()
    assert sent == [("/api/auth/sign-in", {"password": "typed"}, 0)]


def test_session_that_ends(folders, make_site, monkeypatch):
    site = command.Site(make_site(), folders.data)
    monkeypatch.setattr(command, "_SESSION_SECONDS", 1)
    site.get("/api/runs")
    time.sleep(1.1)
    assert site.get("/api/runs") == {"runs": []}


def test_no_login(make_site, tmp_path, capsys):
    assert command.main(["--url", make_site(login=False)]) == 0


def test_no_site(folders, capsys):
    arguments = ["--url", "http://127.0.0.1:9", "--data", str(folders.data)]
    assert command.main(arguments) == 1
    assert "Start memoria serve" in capsys.readouterr().err
