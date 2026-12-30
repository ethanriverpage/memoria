"""The index of what runs couldn't process, and its endpoints."""

import json
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from common.failures import FailureTracker
from common.failures.accounting import ExportCheck
from common.failures.outcomes import FailedCopy, recording
from common.runs.events import JsonlEvents
from tests.helpers.media import picture
from viewer import auth
from viewer.api.routes import issues, runs
from viewer.runs.issues import Filter, IssueIndex, Source
from viewer.runs.manager import RunError
from viewer.site import create_site

from .conftest import wait_for, wait_until_over

FIRST, SECOND = "run_000000000001", "run_000000000002"
SECRET = "SECRET TEXT"


class Outputs:
    """Makes the output of runs, with the reports that memoria would write."""

    def __init__(self, root: Path):
        self.exports = root / "exports"
        self.output = root / "output"
        self.exports.mkdir(exist_ok=True)
        self.root = root

    def source(self, id, number, *exports, checked=None):
        events = self.root / f"{id}.jsonl"
        for name in exports if checked is None else checked:
            JsonlEvents(str(events), id).emit(
                "export_checked", exports=[name], status="complete", unaccounted=0
            )
        (self.output / id).mkdir(parents=True, exist_ok=True)
        return Source(id, number, self.output / id, list(exports), events)

    def tracker(self, export, processor="Google Photos"):
        slug = processor.lower().replace(" ", "_")
        name = f"{export}_{slug}_0123abcd"
        return FailureTracker(processor, f"/pre/{name}", report_namespace=name)

    def unmatched(self, id, export, name="a.jpg", seed=1):
        photo = picture(self.exports / export / "Album" / name, seed)
        tracker = self.tracker(export)
        tracker.add_orphaned_media(photo, "No matching metadata found", {})
        tracker.handle_failures(self.output / id / "Google/me/photos")


@pytest.fixture
def outputs(tmp_path):
    return Outputs(tmp_path)


@pytest.fixture
def index(tmp_path, outputs):
    found = IssueIndex(tmp_path / "runs.db", outputs.exports)
    found.start()
    yield found
    found.stop()


def names(index, **wanted):
    return [f["name"] for f in index.list(Filter(**wanted), 100, 0)["files"]]


class TestIndex:
    def test_kinds_and_details(self, index, outputs):
        source = outputs.source(FIRST, 1, "google-me-1")
        outputs.unmatched(FIRST, "google-me-1")
        lost = picture(outputs.exports / "google-me-1/Album/Folder/lost.jpg", 2)
        damaged = picture(outputs.exports / "google-me-1/Album/damaged.jpg", 3)
        tracker = outputs.tracker("google-me-1", "Google Chat")
        tracker.add_failed_copy(FailedCopy(str(damaged), "copy_failed", SECRET, ()))
        for _ in range(2):  # Two messages without their file
            tracker.add_orphaned_metadata(
                {"filename": "gone.jpg", "text": SECRET},
                "Media file not found in filesystem",
                {"content": SECRET},
            )
        tracker.add_export_failure("no_media_files")
        tracker.handle_failures(outputs.output / FIRST / "Google/me/chat")
        check = ExportCheck(
            outputs.output / FIRST / "Google/me",
            "google-me-1",
            "Google",
            lost.parents[2],
        )
        with recording() as outcomes:
            outcomes.report(outputs.exports / "google-me-1/Album/a.jpg")
            outcomes.report(damaged)
            check.look_at(lost.parents[2], outcomes)
        assert check.finish().unaccounted == 1
        index.read(source)

        found = index.summarize(Filter())
        assert [(k["kind"], k["total"]) for k in found["kinds"]] == [
            ("unmatched_media", 1),
            ("not_accounted", 1),
            ("failed_file", 1),
            ("missing_media", 2),
        ]
        assert (found["left"], found["total"], found["unchecked"]) == (5, 5, [])
        assert found["platforms"] == [{"name": "Google", "count": 5}]
        assert found["exports"] == [{"name": "google-me-1", "count": 5}]
        (file,) = index.list(Filter(kind="not_accounted"), 10, 0)["files"]
        assert (file["name"], file["folder"]) == ("lost.jpg", "Album/Folder")
        assert file["media_type"] == "image"
        assert names(index, platforms=["Google"], exports=["google-me-1", "x"])
        assert not names(index, platforms=["Discord"]) + names(index, exports=["x"])
        assert file["has_file"] and file["file_date"] and file["size"] > 0
        path, name = index.file(file["id"])
        assert name == "lost.jpg" and path.read_bytes() == lost.read_bytes()
        assert outputs.output in path.parents  # The copy in issues/

        missing = index.list(Filter(kind="missing_media"), 10, 0)["files"]
        assert [f["name"] for f in missing] == ["gone.jpg"] * 2
        assert not any(f["has_file"] for f in missing)
        with pytest.raises(RunError):
            index.file(missing[0]["id"])
        everything = json.dumps([found, index.list(Filter(), 100, 0)])
        assert SECRET not in everything
        assert SECRET.encode() not in (outputs.root / "runs.db").read_bytes()

    def test_the_same_file_in_several_runs_is_one_issue(self, index, outputs):
        for number, id in enumerate((FIRST, SECOND), 1):
            outputs.unmatched(id, "google-me-1")
            # Two exports of one account can have the same file as well
            outputs.unmatched(id, "google-me-2")
            index.read(outputs.source(id, number, "google-me-1", "google-me-2"))
        assert names(index) == ["a.jpg"]
        assert names(index, run=FIRST) == names(index, run=SECOND) == ["a.jpg"]
        assert names(index, run="run_000000000009") == []

    def test_solved_once_a_later_run_accounts_for_it(self, index, outputs):
        outputs.unmatched(FIRST, "google-me-1")
        outputs.unmatched(FIRST, "google-me-2", "b.jpg", 2)
        index.read(outputs.source(FIRST, 1, "google-me-1", "google-me-2"))
        assert names(index) == ["a.jpg", "b.jpg"]
        # A run that was stopped says nothing about the files
        index.read(outputs.source(SECOND, 2, "google-me-1", checked=[]))
        assert names(index) == ["a.jpg", "b.jpg"]
        index.read(outputs.source(SECOND, 2, "google-me-1"))
        assert names(index) == ["b.jpg"]
        # The order in which outputs are read doesn't matter
        outputs.unmatched(FIRST, "google-me-1", "c.jpg", 3)
        index.read(outputs.source(FIRST, 1, "google-me-1", "google-me-2"))
        assert names(index) == ["b.jpg"]

    def test_exports_that_were_not_checked(self, index, outputs):
        index.read(outputs.source(FIRST, 1, "google-me-1", "google-me-2", checked=[]))
        assert index.summarize(Filter())["unchecked"] == ["google-me-1", "google-me-2"]
        index.read(outputs.source(SECOND, 2, "google-me-2"))
        assert index.summarize(Filter())["unchecked"] == ["google-me-1"]

    def test_reviewed_can_be_undone_and_survives_another_run(self, index, outputs):
        outputs.unmatched(FIRST, "google-me-1")
        index.read(outputs.source(FIRST, 1, "google-me-1"))
        reason = index.summarize(Filter())["kinds"][0]["reasons"][0]["reason"]
        assert index.review(Filter(reason="other"), None, True) == []
        assert len(index.review(Filter(reason=reason), None, True)) == 1
        assert index.review(Filter(), None, True) == []
        outputs.unmatched(SECOND, "google-me-1")
        index.read(outputs.source(SECOND, 2, "google-me-1"))
        assert names(index, reviewed=False) == []
        (file,) = index.list(Filter(reviewed=True), 10, 0)["files"]
        assert index.summarize(Filter(reviewed=False))["left"] == 0
        assert index.review(Filter(), [file["id"]], False) == [file["id"]]
        assert names(index, reviewed=False) == ["a.jpg"]
        assert index.file(file["id"])[0].is_file()

    def test_only_files_in_exports_or_issues(self, index, outputs):
        source = outputs.source(FIRST, 1, "google-me-1")
        secret = outputs.root / "secret.jpg"
        picture(secret, 1)
        photos = outputs.output / FIRST / "Google/me/photos"
        link = outputs.exports / "google-me-1/link.jpg"
        link.parent.mkdir(parents=True)
        link.symlink_to(secret)
        tracker = outputs.tracker("google-me-1")
        for path, copied_to in (
            (secret, None),
            (secret, "../../../../../secret.jpg"),
            (secret, str(secret)),
            (link, None),
            (outputs.exports / "google-me-1/../../secret.jpg", None),
        ):
            tracker.add_orphaned_media(path, "No matching metadata found", {})
            entry = tracker.orphaned_media[-1]
            entry["file_path"] = str(path)
            entry["context"] = {"copied_to": copied_to} if copied_to else {}
        tracker.save_report(photos)
        index.read(source)
        files = index.list(Filter(), 10, 0)["files"]
        assert files and not any(f["has_file"] for f in files)

    def test_output_that_is_gone(self, index, outputs):
        outputs.unmatched(FIRST, "google-me-1")
        source = outputs.source(FIRST, 1, "google-me-1")
        index.read(source)
        # Its drive isn't connected
        os.rename(outputs.output, outputs.root / "away")
        index.read(source)
        assert names(index) == ["a.jpg"]
        os.rename(outputs.root / "away", outputs.output)
        os.rename(source.output, outputs.root / "deleted")
        index.read(source)
        assert names(index) == []


@pytest.fixture
def make_client(tmp_path):
    def make(manager, sign_in=True):
        api = FastAPI()
        api.include_router(issues.router)
        api.include_router(runs.router)
        api.add_exception_handler(RunError, runs.handle_run_error)
        api.state.runs = manager
        password = tmp_path / "password.json"
        auth.set_password(password, "correct horse")
        client = TestClient(create_site(api, auth.Authenticator(password), tmp_path))
        if sign_in:
            client.post("/api/auth/sign-in", json={"password": "correct horse"})
        return client

    return make


@pytest.fixture
def older(tmp_path):
    """Output of the command line with one photo that has no details."""
    root = tmp_path / "older-root"
    root.mkdir()
    outputs = Outputs(root)
    outputs.unmatched("out", "google-me-1")
    return outputs.output / "out"


class TestApi:
    PATHS = [
        ("GET", "/api/issues"),
        ("GET", "/api/issues/overlays"),
        ("GET", "/api/issues/files"),
        ("GET", "/api/issues/files/0123456789abcdef"),
        ("GET", "/api/issues/files/0123456789abcdef/thumbnail"),
        ("POST", "/api/issues/reviewed"),
    ]

    @pytest.mark.parametrize(("method", "path"), PATHS)
    def test_needs_the_login(self, make_client, manager, method, path):
        client = make_client(manager, sign_in=False)
        assert client.request(method, path, json={}).status_code == 401

    def test_names_need_a_password(self, make_client, make_manager):
        client = make_client(make_manager(show_names=False))
        assert client.get("/api/issues").json()["shows_files"] is False
        for method, path in self.PATHS[2:]:
            answer = client.request(method, path, json={"reviewed": True})
            assert answer.status_code == 403, path

    def test_from_the_report_to_the_picture(self, make_client, make_manager, older):
        client = make_client(make_manager(older_output=older))
        found = wait_for(lambda: (a := client.get("/api/issues").json())["total"] and a)
        assert found["shows_files"] and found["unchecked"] == ["google-me-1"]
        (file,) = client.get("/api/issues/files?kind=unmatched_media").json()["files"]
        assert "path" not in file and str(older) not in json.dumps([found, file])
        url = f"/api/issues/files/{file['id']}"
        answer = client.get(url)
        assert answer.headers["content-type"] == "image/jpeg"
        assert answer.content.startswith(b"\xff\xd8")
        original = client.get(f"{url}?original=true")
        assert original.headers["content-disposition"].startswith("attachment")
        assert original.content == answer.content
        assert client.get(f"{url}/thumbnail").content.startswith(b"\xff\xd8")
        assert client.get("/api/issues/overlays").json() == {"runs": []}

        body = {"reviewed": True, "ids": [file["id"]]}
        assert client.post("/api/issues/reviewed", json=body).json() == {
            "ids": body["ids"]
        }
        assert client.get("/api/issues?reviewed=false").json()["total"] == 0
        body["reviewed"] = False
        assert client.post("/api/issues/reviewed", json=body).json() == {
            "ids": body["ids"]
        }

    @pytest.mark.parametrize(
        "id", ["..%2f..%2fsecret", "%2fetc%2fpasswd", "a.jpg", "0" * 15, "0" * 16]
    )
    def test_takes_only_known_ids(self, make_client, manager, id):
        client = make_client(manager)
        for path in (f"/api/issues/files/{id}", f"/api/issues/files/{id}/thumbnail"):
            assert client.get(path).status_code in (404, 422)

    def test_a_run_adds_its_issues(self, make_client, manager, folders):
        folders.export("google-me-1", "lost-files")
        client = make_client(manager)
        run = client.post("/api/runs", json={"exports": ["google-me-1"]}).json()
        over = wait_until_over(manager, run)
        assert over["files_unaccounted"] == 2 and over["folders_unreadable"] == 1
        assert over["progress"]["accounts"][0]["left_out"] == {"thumbnail": 3}
        found = wait_for(
            lambda: (a := client.get(f"/api/issues?run={run['id']}").json())["total"]
            and a
        )
        (kind,) = found["kinds"]
        assert (kind["kind"], found["unchecked"]) == ("not_accounted", ["google-me-1"])
