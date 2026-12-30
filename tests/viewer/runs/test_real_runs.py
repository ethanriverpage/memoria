"""Runs of the real memoria on the sample exports."""

import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

import pytest
import requests

from common.upload.immich import upload as immich_upload
from tests.helpers.fake_immich import KEY, FakeImmich
from tests.helpers.media import picture, write_tags
from tests.helpers.sample_exports import copy_sample_exports
from tests.helpers.snapchat_overlays import make_unclear_export
from viewer.auth import set_password
from viewer.runs.manager import RunManager
from viewer.immich import ImmichSettings
from viewer.runs.processes import find_processes

from .conftest import wait_for, wait_until_over
from .test_parts import ROOT

PASSWORD = "correct horse"
SNAPCHAT = "snapchat-alexrivera-20240610"
NAMES = [
    "google-alexrivera-20251007",
    "imessage-iph13p-20251101",
    "imessage-mac-20251202",
    SNAPCHAT,
]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool"),
]


@pytest.fixture
def exports(folders):
    root = copy_sample_exports(folders.exports, NAMES)
    # A photo that is set aside, as no details can be added to it
    photo = min((root / NAMES[0] / "Voice/Calls").glob("*.jpg"))
    photo.write_bytes(b"\xff\xd8\xff\xe0" + bytes(2000))
    return root


@pytest.fixture
def make_real(folders, exports):
    managers = []

    def make(**options):
        defaults = {"poll_seconds": 0.1, "stop_seconds": 5.0, "show_names": True}
        options = {**defaults, **options}
        manager = RunManager(folders.data, exports, folders.output, **options)
        managers.append(manager)
        manager.start()
        return manager

    yield make
    for manager in managers:
        manager.stop()
    for path in (folders.data / "runs").glob("*_*"):
        for process in find_processes(path.name):
            os.kill(process.pid, signal.SIGKILL)


@pytest.fixture
def immich(tmp_path):
    with FakeImmich(tmp_path) as server:
        yield server


def wait_until_checked(manager, run):
    """Wait for the check that follows an upload."""

    def is_over():
        check = manager.get(run["id"])["check"]
        return check and check["finished_at"]

    wait_for(is_over, 60)
    return manager.get(run["id"])


def put_immich_in_path(tmp_path, monkeypatch, script):
    fake = tmp_path / "bin/immich"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\n{script}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")


def command_lines(run_id):
    pids = ",".join(str(p.pid) for p in find_processes(run_id))
    if not pids:
        return ""
    command = ["ps", "-ww", "-o", "args=", "-p", pids]
    return subprocess.run(command, capture_output=True, text=True).stdout


def test_matched_overlays_can_be_uploaded(
    make_real, exports, immich, tmp_path, monkeypatch
):
    monkeypatch.setenv("PATH", immich.environment()["PATH"])
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"IMMICH_INSTANCE_URL={immich.url}\nIMMICH_API_KEY={KEY}\n"
        "IMMICH_TAG_PLATFORMS=false\n"
    )
    export = make_unclear_export(exports).name
    manager = make_real(env_file=env_file)
    run = wait_until_over(manager, manager.create([export], upload=True), 60)
    run = wait_until_checked(manager, run)
    assert (run["check"]["status"], run["upload_again"]) == ("complete", None)

    case = manager.overlay_cases(run["id"])[0]
    manager.match_overlays(run["id"], case["id"], [0, 1])
    # The page asks for this check
    first = run["check"]["id"]
    manager.start_check(run["id"])
    wait_for(
        lambda: (check := manager.get(run["id"])["check"])["id"] != first
        and check["finished_at"],
        60,
    )
    run = manager.get(run["id"])
    assert run["files_missing"] == 2
    assert run["upload_again"]["status"] == "available"

    again = wait_until_over(manager, manager.upload_again(run["id"]), 60)
    assert again["upload_result"] == "complete"
    assert sum(u["new"] for u in again["progress"]["uploads"]) == 2


def test_copies_go_to_the_trash(folders, make_real, immich, tmp_path, monkeypatch):
    """The same photo twice in an output, from before copies were recognized."""
    immich.reads_details = True
    for name, value in immich.environment().items():
        monkeypatch.setenv(name, value)
    manager = make_real()
    run = manager.create([NAMES[2]], upload=True)
    run = wait_until_checked(manager, wait_until_over(manager, run, 60))
    folder = folders.output / run["output"] / "Copies/x/posts"
    for name, progressive in (("a.jpg", False), ("b.jpg", True)):
        path = picture(folder / name, 1, progressive=progressive)
        write_tags(path, "-DateTimeOriginal=2021:07:25 12:30:41")
    immich_upload(path=str(folder), album="Copies/x", url=immich.url, key=KEY)

    def wait_until_cleaned():
        wait_for(lambda: not manager.get(run["id"])["is_cleaning_up"], 60)
        return manager.get(run["id"])["copies"]

    def in_trash():
        return [a["name"] for a in immich.assets.values() if a["isTrashed"]]

    manager.clean_up_copies(run["id"])
    copies = wait_until_cleaned()
    assert (copies["counts"]["extra"], copies["movable"], in_trash()) == (1, 1, [])
    manager.clean_up_copies(run["id"], 1)
    copies = wait_until_cleaned()
    assert (copies["counts"]["moved"], copies["movable"], len(in_trash())) == (1, 0, 1)
    assert in_trash()[0] in ("a.jpg", "b.jpg")


@pytest.mark.parametrize("source", ["env_file", "page"])
def test_uploads_without_showing_the_key(
    folders, make_real, immich, tmp_path, monkeypatch, source
):
    # Shows everything it gets, as a real tool may do in an error
    monkeypatch.setenv("FAKE_IMMICH_SHOWS_ALL", "1")
    monkeypatch.setenv("PATH", immich.environment()["PATH"])
    env_file = tmp_path / ".env"
    if source == "page":
        settings = ImmichSettings(folders.data, env_file)
        settings.connect(immich.url, KEY)
        settings.update(2, False)
    else:
        env_file.write_text(
            f"IMMICH_INSTANCE_URL={immich.url}\nIMMICH_API_KEY={KEY}\n"
            "IMMICH_UPLOAD_CONCURRENCY=2\nIMMICH_TAG_PLATFORMS=false\n"
        )
    manager = make_real(env_file=env_file)
    run = manager.create(NAMES, upload=True)
    arguments = ""
    while manager.get(run["id"])["state"] in ("queued", "running"):
        arguments += command_lines(run["id"])
        time.sleep(0.1)
    run = wait_until_checked(manager, run)
    assert (run["state"], run["upload_result"]) == ("succeeded", "complete")
    # What was set aside is not uploaded, and nothing else is missing
    files = run["progress"]["files"]
    assert run["files_set_aside"] == files["set_aside"] > 0
    uploaded = sum(u["files"] for u in run["progress"]["uploads"])
    assert uploaded == files["succeeded"] - files["set_aside"]
    albums = {u["album"] for u in run["progress"]["uploads"]}
    assert "iMessage/iph13p" in albums and "Google/alexrivera/photos" in albums
    # The page promises these before the run
    assert albums <= {a for name in NAMES for a in manager.exports.albums(name)}

    # The check looked for the same files, and only read
    counts = run["check"]["counts"]
    assert run["check"]["status"] == "complete"
    assert counts["files"] == uploaded
    assert counts["found"] == uploaded - counts["unsupported"]
    # Both phones were processed together, so their album isn't known
    assert (counts["not_in_album"], counts["album_unknown"]) == (0, 76)

    assert immich.assets  # The key did reach Immich
    assert {c[c.index("-c") + 1] for c in immich.commands} == {"2"}
    assert not immich.tags
    assert sum(u["new"] for u in run["progress"]["uploads"]) == len(immich.assets)
    assert "memoria.py" in arguments
    assert KEY not in arguments
    page = manager.events(run["id"], 0, 1000)
    answers = repr([run, page, manager.recent(9), manager.problems(run["id"])])
    assert KEY not in answers
    written = [p for p in folders.data.rglob("*") if p.is_file() and not p.is_symlink()]
    assert {"runs.db", "events.jsonl"} <= {p.name for p in written}
    assert any(p.suffix == ".log" for p in written)
    written += [p for p in folders.output.rglob("*") if p.is_file()]
    # Only where the page keeps it
    kept = [folders.data / "immich.json"] if source == "page" else []
    assert [p for p in written if KEY.encode() in p.read_bytes()] == kept
    assert KEY not in repr(manager.__dict__)

    # Names can be asked for, but no paths outside of the folders
    log = "".join(manager.log(run["id"]))
    assert [album for album in albums if f" -> {album} from " not in log] == []
    assert KEY not in log and str(folders.data.parent) not in log
    for problem in manager.problems(run["id"]):
        names, unnamed = manager.problem_files(run["id"], problem["reason"])
        assert len(names) + unnamed >= problem["count"]
        assert not [name for name in names if name.startswith("/")]


def test_refused_key_is_not_a_success(make_real, tmp_path, monkeypatch):
    put_immich_in_path(tmp_path, monkeypatch, "[ $1 != server-info ]")
    monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("IMMICH_API_KEY", KEY)
    manager = make_real()
    run = wait_until_over(manager, manager.create([SNAPCHAT], upload=True), 90)
    assert run["state"] == "succeeded"
    assert (run["upload_result"], run["upload_reason"]) == (
        "not_attempted",
        "immich_auth_failed",
    )


def test_upload_again_finishes_a_partial_upload(folders, make_real, immich, monkeypatch):
    """The albums come from the folders of the output, not from the exports."""
    for name, value in immich.environment().items():
        monkeypatch.setenv(name, value)
    immich.uploads_left = 100
    names = [n for n in NAMES if n != "imessage-mac-20251202"]
    names.append("instagram-alexrivera-20251007")
    copy_sample_exports(folders.exports, names[-1:])
    manager = make_real()
    first = wait_until_over(manager, manager.create(names, upload=True), 90)
    assert (first["state"], first["upload_result"]) == ("succeeded", "incomplete")

    def files():
        return sorted(str(p) for p in folders.output.rglob("*"))

    before = files()
    assert len(immich.assets) == 100
    first = wait_until_checked(manager, first)
    counts = first["check"]["counts"]
    assert first["check"]["status"] == "missing"
    # Files with the same photo count as one asset
    assert counts["found"] >= 100 and counts["missing"] > 100
    assert first["upload_again"]["missing"] == counts["missing"]
    again = wait_until_over(manager, manager.upload_again(first["id"]), 60)
    assert (again["state"], again["upload_result"]) == ("failed", "incomplete")
    assert len(immich.assets) == 100
    immich.uploads_left = None
    again = wait_until_over(manager, manager.upload_again(again["id"]), 60)
    assert (again["state"], again["upload_result"]) == ("succeeded", "complete")
    assert again["files_set_aside"] == first["files_set_aside"] > 0
    assert files() == before

    again = wait_until_checked(manager, again)
    assert again["check"]["status"] == "complete"
    assert again["check"]["counts"]["not_in_album"] == 0
    assert manager.get(first["id"])["upload_again"]["missing"] == 0
    assert files() == before

    # Everything arrived once, and in the same albums as the first time
    uploads = {u["album"]: u for u in again["progress"]["uploads"]}
    assert set(uploads) == {u["album"] for u in first["progress"]["uploads"]}
    assert sum(u["new"] for u in uploads.values()) == len(immich.assets) - 100
    assert sum(u["already_uploaded"] for u in uploads.values()) >= 100
    assert set(uploads) == {a["name"] for a in immich.albums.values()}
    in_albums = set().union(*(a["assets"] for a in immich.albums.values()))
    assert in_albums == set(immich.assets)


def test_same_files_as_the_command_line(folders, exports, make_real, tmp_path):
    """Several exports are passed on as links, which must not make a difference."""
    manager = make_real()
    run = wait_until_over(manager, manager.create(NAMES), 90)
    assert run["state"] == "succeeded"
    subprocess.run(
        [sys.executable, str(ROOT / "memoria.py"), "--originals", str(exports)]
        + ["-o", str(tmp_path / "direct"), "--skip-upload"],
        cwd=tmp_path,
        env={**os.environ, "PREPROCESSING_DIR": str(tmp_path / "pre")},
        check=True,
        capture_output=True,
    )

    def files(root):
        # Numbers at the end of names can differ between runs
        return sorted(
            re.sub(r"_\d+(?=\.\w+$)", "", str(p.relative_to(root)))
            for p in root.rglob("*")
            if p.is_file()
        )

    assert files(folders.output / run["output"]) == files(tmp_path / "direct")
    assert not (folders.data / "runs" / run["id"] / "temporary").exists()


@pytest.fixture
def parallel(monkeypatch):
    """Use --parallel, which the site itself never does."""
    command = RunManager._command
    environment = RunManager._environment
    monkeypatch.setattr(
        RunManager, "_command", lambda self, *a: [*command(self, *a), "--parallel"]
    )
    monkeypatch.setattr(
        RunManager,
        "_environment",
        lambda self, run: {**environment(self, run), "MEMORIA_PROCESSES": "3"},
    )


def wait_for_workers(manager, run):
    def working():
        processors = manager.get(run["id"])["progress"]["processors"]
        return processors and len(find_processes(run["id"])) >= 4

    wait_for(working, 60)


@pytest.mark.parametrize("action", ["cancel", "kill", "kill-during-restart"])
def test_parallel_workers_are_stopped(make_real, parallel, action):
    manager = make_real()
    run = manager.create(NAMES)
    wait_for_workers(manager, run)
    pid = manager._db.get(run["id"]).pid
    if action == "cancel":
        manager.cancel(run["id"])
    elif action == "kill":
        os.kill(pid, signal.SIGKILL)
    else:
        manager.stop()
        os.kill(pid, signal.SIGKILL)
        assert find_processes(run["id"])  # The workers go on
        manager = make_real()
    run = wait_until_over(manager, run, 60)
    assert find_processes(run["id"]) == []
    expected = {
        "cancel": ("cancelled", None),
        "kill": ("failed", "stopped_unexpectedly"),
        "kill-during-restart": ("interrupted", "site_was_stopped"),
    }
    assert (run["state"], run["reason"]) == expected[action]
    assert run["output_is_partial"]


class Site:
    """memoria serve as a separate process."""

    def __init__(self, folders, cwd):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/api"
        self.command = [sys.executable, str(ROOT / "memoria.py"), "serve"]
        self.command += ["--data", str(folders.data), "--port", str(self.port)]
        self.command += ["--run-exports", str(folders.exports)]
        self.command += ["--run-output", str(folders.output)]
        self.cwd = cwd
        self.session = requests.Session()
        self.session.trust_env = False
        self.start()

    def start(self):
        self.process = subprocess.Popen(
            self.command,
            cwd=self.cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def up():
            assert self.process.poll() is None
            try:
                return self.session.get(f"{self.url}/auth/status").ok
            except requests.ConnectionError:
                return False

        wait_for(up)
        self.session.post(f"{self.url}/auth/sign-in", json={"password": PASSWORD})

    def kill(self):
        self.process.kill()
        self.process.wait()

    def get(self, path):
        response = self.session.get(self.url + path)
        response.raise_for_status()
        return response.json()


def test_real_restart_of_the_site(folders, exports, tmp_path):
    set_password(folders.data / "password.json", PASSWORD)
    site = Site(folders, tmp_path)
    run = None
    try:
        assert site.get("/runs/status")["enabled"]
        listed = {e["name"]: e["processors"] for e in site.get("/runs/exports")["exports"]}
        assert listed[SNAPCHAT] == ["Snapchat Memories"]
        run = site.session.post(f"{site.url}/runs", json={"exports": NAMES}).json()
        path = f"/runs/{run['id']}"
        wait_for(lambda: site.get(path)["progress"]["current"], 60)
        site.kill()
        assert find_processes(run["id"])
        site.start()
        assert site.get(path)["state"] == "running"
        wait_for(lambda: site.get(path)["state"] != "running", 90)
        assert site.get(path)["state"] == "succeeded"
        types = [e["type"] for e in site.get(f"{path}/events?limit=1000")["events"]]
        assert types.count("run_started") == types.count("run_finished") == 1
    finally:
        site.kill()
        for process in find_processes(run["id"]) if run else []:
            os.kill(process.pid, signal.SIGKILL)
