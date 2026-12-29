"""Choosing overlays in the web interface, with the output of the real memoria."""

import io
import shutil
import threading

import pytest
from PIL import Image

from tests.helpers.snapchat_overlays import make_unclear_export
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
        assert Image.open(io.BytesIO(picture.content)).mode == "RGBA"

    assert client.post(url, json={"overlays": [1, 0]}).json() == {"saved": True}
    assert cases_of(client, run) == [second, third]
    made = (folders.output / run["output"]).rglob("*20240301*")
    assert {p.suffix for p in made} == {".mkv"}
    assert code(client.post(url, json={"overlays": [1, 0]})) == "CASE_NOT_FOUND"


@pytest.mark.parametrize(
    "chosen", [[0], [0, 0], [0, 2], [0, -1], [0, "1"], [0, True], [0, 1, None], "0"]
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
