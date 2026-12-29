"""Choosing overlays in the web interface, with the output of the real memoria."""

import io
import shutil
import threading
from pathlib import Path

import pytest
from PIL import Image

from tests.helpers.snapchat_overlays import make_unclear_export
from viewer.db import get_connection
from viewer.runs import overlays

from .conftest import wait_for, wait_until_over
from .test_api import code, make_client  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (shutil.which("ffmpeg") and shutil.which("exiftool")),
        reason="needs ffmpeg and exiftool",
    ),
]


@pytest.fixture(scope="module")
def processed(tmp_path_factory):
    """The output of a run, made once."""
    from processors.snapchat_messages.processor import SnapchatMessagesProcessor

    root = tmp_path_factory.mktemp("unclear")
    export = make_unclear_export(root / "exports")
    cache = SnapchatMessagesProcessor.preprocess(str(export), str(root / "cache"))
    folder = root / "out/Snapchat/alexrivera"
    assert SnapchatMessagesProcessor.process(cache, str(folder))
    return root / "out"


@pytest.fixture
def run(manager, folders, processed):
    folders.export("a")
    run = wait_until_over(manager, manager.create(["a"], upload=False))
    output = folders.output / run["output"]
    shutil.copytree(processed, output, dirs_exist_ok=True)
    return run


@pytest.fixture
def client(make_client, manager):  # noqa: F811
    return make_client(manager)


def cases_of(client, run):
    return client.get(f"/api/runs/{run['id']}/overlays").json()["cases"]


def test_from_the_list_to_the_new_video(client, folders, run):
    first, second, third = cases_of(client, run)
    assert first["created"] == "2024-03-01T10:30:45Z"
    assert (first["videos"], first["overlays"]) == (2, 2)
    assert first["messages"] == [
        {
            "sender": "bea",
            "is_sender": False,
            "is_group": False,
            "conversation": "bea",
            "content": "Look at this",
        }
    ]
    assert [m["conversation"] for m in second["messages"]] == ["carl", "Hiking"]

    url = f"/api/runs/{run['id']}/overlays/{first['id']}"
    video = client.get(f"{url}/videos/1", headers={"Range": "bytes=0-99"})
    assert (video.status_code, len(video.content)) == (206, 100)
    assert video.headers["content-type"] == "video/mp4"
    for number in (0, 1):  # One of them is in Snapchat's own container
        picture = client.get(f"{url}/overlays/{number}")
        assert picture.headers["content-type"] == "image/png"
        image = Image.open(io.BytesIO(picture.content))
        assert (image.mode, image.size) == ("RGBA", (180, 320))
        cropped = client.get(f"{url}/overlays/{number}?cropped=true")
        assert Image.open(io.BytesIO(cropped.content)).size == (180, 41)

    assert client.post(url, json={"overlays": [1, 0]}).json() == {
        "saved": True,
        "upload": None,
    }
    assert cases_of(client, run) == [second, third]
    made = (folders.output / run["output"]).rglob("*20240301*")
    assert {p.suffix for p in made} == {".mkv"}
    assert code(client.post(url, json={"overlays": [1, 0]})) == "CASE_NOT_FOUND"


@pytest.mark.parametrize(
    "chosen", [[0], [0, 2], [0, -1], [0, "1"], [0, True], [0, 1, None], "0"]
)
def test_refuses_what_does_not_fit(client, run, chosen):
    before = cases_of(client, run)
    url = f"/api/runs/{run['id']}/overlays/{before[0]['id']}"
    assert client.post(url, json={"overlays": chosen}).status_code == 422
    assert cases_of(client, run) == before


def test_unknown_files(client, run):
    id = cases_of(client, run)[0]["id"]
    url = f"/api/runs/{run['id']}/overlays"
    assert client.get(f"{url}/{id}/videos/2").status_code == 404
    assert client.get(f"{url}/{id}/videos/-1").status_code == 422
    assert client.get(f"{url}/{'0' * 16}/overlays/0").status_code == 404
    assert client.get(f"{url}/..%2F..%2Fx/overlays/0").status_code in (404, 422)


def test_a_failure_keeps_the_case(client, folders, run):
    before = cases_of(client, run)
    folder = next((folders.output / run["output"]).rglob("2024-03-01T*/overlays"))
    for path in folder.iterdir():
        path.write_bytes(b"damaged")
    url = f"/api/runs/{run['id']}/overlays/{before[0]['id']}"
    assert code(client.get(f"{url}/overlays/0")) == "OVERLAY_DAMAGED"
    answer = client.post(url, json={"overlays": [0, 1]})
    assert (answer.status_code, code(answer)) == (500, "NOT_SAVED")
    assert str(folders.output) not in answer.text
    assert cases_of(client, run) == before
    assert client.post(url, json={"overlays": [None, None]}).status_code == 200


def test_the_output_is_left_alone_meanwhile(client, manager, run, monkeypatch):
    first, second, third = cases_of(client, run)
    started, go_on = threading.Event(), threading.Event()

    def wait(*args):
        started.set()
        assert go_on.wait(20)

    monkeypatch.setattr(overlays, "apply_matches", wait)
    save = threading.Thread(
        target=manager.match_overlays, args=(run["id"], first["id"], [0, 1])
    )
    save.start()
    assert started.wait(20)
    try:
        assert cases_of(client, run) == [second, third]
        url = f"/api/runs/{run['id']}/overlays/{first['id']}"
        assert code(client.post(url, json={"overlays": [0, 1]})) == "ALREADY_SAVING"
        found = manager._find(run["id"])
        with pytest.raises(overlays.RunError, match="Overlays are being added"):
            manager._require_no_matching(found)
    finally:
        go_on.set()
        save.join()
    manager._require_no_matching(found)


def test_waits_for_the_end_of_a_check(client, manager, run, monkeypatch):
    case = cases_of(client, run)[0]
    url = f"/api/runs/{run['id']}/overlays/{case['id']}"
    with monkeypatch.context() as patch:
        patch.setattr(manager, "check", lambda: None)  # So that it stays in the queue
        manager._db.add_check("check_0123456789ab", run["id"])
        assert code(client.post(url, json={"overlays": [0, 1]})) == "OUTPUT_IN_USE"
    wait_for(lambda: not manager.get(run["id"])["is_checking"])
    assert client.post(url, json={"overlays": [None, None]}).status_code == 200


def test_a_run_without_output(client, manager, folders):
    folders.export("b")
    run = wait_until_over(manager, manager.create(["b"], upload=False))
    assert cases_of(client, run) == []
    shutil.rmtree(folders.output / run["output"])
    assert cases_of(client, run) == []
    url = f"/api/runs/{run['id']}/overlays/{'0' * 16}"
    assert code(client.post(url, json={"overlays": []})) == "OUTPUT_MISSING"


@pytest.fixture
def older(tmp_path, processed):
    """Output of the command line, a few folders deep."""
    folder = tmp_path / "older"
    shutil.copytree(processed, folder / "2024/first")
    return folder


def test_older_output(make_client, make_manager, folders, older):  # noqa: F811
    client = make_client(make_manager(older_output=older))
    url = "/api/runs/older/overlays"
    first, second, third = client.get(url).json()["cases"]
    case = f"{url}/{first['id']}"
    assert client.get(f"{case}/videos/0").headers["content-type"] == "video/mp4"
    assert client.get(f"{case}/overlays/0").headers["content-type"] == "image/png"

    assert client.post(case, json={"overlays": [1, 0]}).json() == {
        "saved": True,
        "upload": None,
    }
    assert client.get(url).json()["cases"] == [second, third]
    assert {p.suffix for p in older.rglob("snap-*20240301*")} == {".mkv"}
    assert code(client.post(case, json={"overlays": [1, 0]})) == "CASE_NOT_FOUND"
    assert client.get("/api/runs").json() == {"runs": []}
    # Nothing else can be done with it
    for path in ("", "/problems", "/events"):
        assert client.get(f"/api/runs/older{path}").status_code == 422
    for path in ("/check", "/cancel", "/upload-again"):
        assert client.post(f"/api/runs/older{path}").status_code == 422


def test_same_case_in_two_older_outputs(make_client, make_manager, older):  # noqa: F811
    shutil.copytree(older / "2024/first", older / "2025/second")
    client = make_client(make_manager(older_output=older))
    url = "/api/runs/older/overlays"
    cases = client.get(url).json()["cases"]
    assert len({case["id"] for case in cases}) == 6
    assert client.post(f"{url}/{cases[0]['id']}", json={"overlays": [0, 1]}).is_success
    made = [len([*f.rglob("snap-*20240301*.mkv")]) for f in sorted(older.iterdir())]
    assert sorted(made) == [0, 2]


def test_without_older_output(client):
    url = "/api/runs/older/overlays"
    assert client.get(url).json() == {"cases": []}
    answer = client.post(f"{url}/{'0' * 16}", json={"overlays": []})
    assert code(answer) == "OUTPUT_MISSING"


def test_older_output_on_a_missing_drive(make_client, make_manager, tmp_path):  # noqa: F811
    client = make_client(make_manager(older_output=tmp_path / "gone"))
    assert client.get("/api/runs/older/overlays").json() == {"cases": []}


def test_one_overlay_on_both_videos(client, folders, run):
    case = cases_of(client, run)[1]
    url = f"/api/runs/{run['id']}/overlays/{case['id']}"
    assert client.post(url, json={"overlays": [0, 0]}).json() == {
        "saved": True,
        "upload": None,
    }
    made = (folders.output / run["output"]).rglob("snap-*20240402*")
    assert [p.suffix for p in made] == [".mkv", ".mkv"]


@pytest.fixture
def immich(monkeypatch):
    monkeypatch.setenv("IMMICH_INSTANCE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("IMMICH_API_KEY", "key")


def match(client, id, case, chosen):
    answer = client.post(f"/api/runs/{id}/overlays/{case['id']}", json={"overlays": chosen})
    assert answer.is_success
    return answer.json()["upload"]


def links_of(folders, id):
    root = folders.data / "runs" / id / "matched"
    return {p.relative_to(root).as_posix(): p.resolve() for p in root.rglob("snap-*")}


def test_uploads_only_the_new_videos_together(
    make_client, make_manager, folders, older, immich  # noqa: F811
):
    manager = make_manager(older_output=older, matched_wait_seconds=3600)
    client = make_client(manager)
    first, second, third = client.get("/api/runs/older/overlays").json()["cases"]
    assert match(client, "older", third, [None]) is None
    id = match(client, "older", first, [1, 0])
    assert match(client, "older", second, [None, 0]) == id

    output = older / "2024/first/Snapchat/alexrivera/messages"
    links = links_of(folders, id)
    assert len(links) == 3
    assert {Path(link).parent.as_posix() for link in links} == {
        "Snapchat/alexrivera/messages"
    }
    assert all(path.parent == output and path.suffix == ".mkv" for path in links.values())

    # Others don't wait for it
    folders.export("b")
    other = wait_until_over(manager, manager.create(["b"]))
    assert other["state"] == "succeeded"
    assert manager.get(id)["state"] == "queued"

    manager._matched_wait_until = 0
    run = wait_until_over(manager, {"id": id})
    assert (run["state"], run["upload_result"]) == ("succeeded", "complete")
    assert (run["exports"], run["upload_of"], run["output"]) == ([], id, "")
    wait_for(lambda: (manager.get(id)["check"] or {}).get("status") == "complete")
    # It isn't about any export of the list
    assert list(manager.last_runs()) == ["b"]


def test_a_failed_upload_can_be_repeated(
    make_client, make_manager, folders, older, immich  # noqa: F811
):
    manager = make_manager(older_output=older, matched_wait_seconds=3600)
    client = make_client(manager)
    first, second, _ = client.get("/api/runs/older/overlays").json()["cases"]
    id = match(client, "older", first, [0, 1])
    mode = folders.data / "runs" / id / "matched/upload-mode"
    mode.write_text("fails")
    manager._matched_wait_until = 0
    run = wait_until_over(manager, {"id": id})
    assert run["upload_again"]["albums"] == ["Snapchat/alexrivera/messages"]
    mode.unlink()
    again = wait_until_over(manager, manager.upload_again(id))
    assert (again["upload_of"], again["upload_result"]) == (id, "complete")
    # That one is over, so more videos need another
    assert match(client, "older", second, [0, None]) not in (id, again["id"], None)


def test_same_names_in_two_outputs(
    make_client, make_manager, folders, older, immich  # noqa: F811
):
    shutil.copytree(older / "2024/first", older / "2025/second")
    client = make_client(make_manager(older_output=older, matched_wait_seconds=3600))
    cases = client.get("/api/runs/older/overlays").json()["cases"]
    for case in cases:
        if case["videos"] == 1:
            id = match(client, "older", case, [0])
    links = links_of(folders, id)
    assert len(links) == len(set(links.values())) == 2


def test_waits_across_a_restart(make_manager, make_client, folders, older, immich):  # noqa: F811
    manager = make_manager(older_output=older, matched_wait_seconds=3600)
    client = make_client(manager)
    case = client.get("/api/runs/older/overlays").json()["cases"][0]
    id = match(client, "older", case, [0, 1])
    manager.stop()
    later = make_manager(older_output=older)
    assert wait_until_over(later, {"id": id})["upload_result"] == "complete"


@pytest.mark.parametrize("uploaded", [True, False])
def test_like_the_run(make_client, make_manager, folders, processed, immich, uploaded):  # noqa: F811
    manager = make_manager(matched_wait_seconds=0)
    folders.export("a")
    run = wait_until_over(manager, manager.create(["a"], upload=False))
    if uploaded:
        manager._db.update(run["id"], upload=True, upload_result="complete")
    shutil.copytree(processed, folders.output / run["output"], dirs_exist_ok=True)
    client = make_client(manager)
    id = match(client, run["id"], cases_of(client, run)[0], [0, 1])
    assert bool(id) is uploaded
    if id:
        assert wait_until_over(manager, {"id": id})["upload_result"] == "complete"


def test_a_failure_to_upload_keeps_the_match(
    make_client, make_manager, older, immich, monkeypatch  # noqa: F811
):
    manager = make_manager(older_output=older)
    client = make_client(manager)
    first, second, third = client.get("/api/runs/older/overlays").json()["cases"]
    monkeypatch.setattr(Path, "symlink_to", lambda *args: (_ for _ in ()).throw(OSError()))
    assert match(client, "older", first, [0, 1]) is None
    assert client.get("/api/runs/older/overlays").json()["cases"] == [second, third]


def test_new_videos_are_shown_on_the_site(database, client, folders, run):
    def linked():
        with get_connection() as conn:
            rows = conn.execute("SELECT path FROM processed_files WHERE overlay > ''")
            return {row["path"] for row in rows}

    def videos():
        return {str(p) for p in (folders.output / run["output"]).rglob("*.mkv")}

    before = videos()  # Those whose overlay was clear
    url = f"/api/runs/{run['id']}/overlays/{cases_of(client, run)[0]['id']}"
    assert client.post(url, json={"overlays": [1, None]}).status_code == 200
    assert len(videos() - before) == 1
    wait_for(lambda: linked() == videos())
