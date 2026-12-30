"""What is known of exports, and when they are looked into again."""

import os
import shutil
import threading
import time

import pytest

import viewer.runs.details as details
from tests.helpers.sample_exports import SAMPLES
from viewer.runs.details import ExportDetails
from viewer.runs.exports import ExportFolder
from viewer.runs.messages import MessageFolder

from .conftest import wait_for

MAC = "imessage-mac-20251202"


class Looker:
    """Counts how often each export is looked into, and can be made to wait."""

    def __init__(self):
        self.seen = []
        self.result = {"found": 1}
        self.go_on = threading.Event()
        self.go_on.set()

    def __call__(self, path):
        self.seen.append(path.name)
        assert self.go_on.wait(20)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def look():
    looker = Looker()
    yield looker
    looker.go_on.set()


@pytest.fixture
def make(tmp_path, look):
    made = []

    def make():
        made.append(ExportDetails(tmp_path / "runs.db", {"files": look}))
        return made[-1]

    yield make
    for item in made:
        item.stop()


@pytest.fixture
def export(tmp_path, monkeypatch):
    """Return a function that makes exports, which count as old ones."""
    monkeypatch.setattr(details, "_SETTLED_SECONDS", -60)

    def export(name="a"):
        (tmp_path / name / "folder").mkdir(parents=True)
        (tmp_path / name / "file.json").write_text("{}")
        return ("files", tmp_path / name)

    return export


@pytest.fixture
def later(monkeypatch):
    """Compare exports every time."""
    return lambda: monkeypatch.setattr(details, "_COMPARE_SECONDS", 0)


def test_is_kept_after_a_restart(make, export, look):
    key = export()
    first = make()
    assert first.get([key]) == ({key: {"found": 1}}, False)
    first.stop()
    look.go_on.clear()  # It would wait if it looked again
    second = make()
    assert second.get([key], wait=False)[0] == {key: {"found": 1}}
    assert second.get([key]) == ({key: {"found": 1}}, False)
    assert look.seen == ["a"]


@pytest.mark.parametrize("change", ["new file", "new folder", "in a folder", "content"])
def test_looks_again_after_a_change(make, export, look, later, change):
    key = export()
    known = make()
    known.get([key])
    later()
    known.get([key])
    assert look.seen == ["a"]
    path = key[1]
    if change == "new file":
        (path / "new.json").touch()
    elif change == "new folder":
        (path / "new").mkdir()
    elif change == "in a folder":
        (path / "folder/new.json").touch()
    else:
        (path / "file.json").write_text("{'more': 1}")
    # File systems can have coarse times
    os.utime(path / "folder" if change == "in a folder" else path, (1, 1))
    look.result = {"found": 2}
    assert known.get([key])[0] == {key: {"found": 2}}
    assert look.seen == ["a", "a"]


def test_a_new_file_is_noticed_right_away(make, export, look):
    key = export()
    known = make()
    known.get([key])
    (key[1] / "new.json").touch()
    os.utime(key[1], (1, 1))
    known.get([key])
    assert look.seen == ["a", "a"]


def test_looks_again_with_other_code(make, export, look, monkeypatch):
    key = export()
    make().get([key])
    monkeypatch.setattr(details, "_read_version", lambda: "new")
    make().get([key])
    assert look.seen == ["a", "a"]


def test_refresh(make, export, look):
    key = export()
    known = make()
    known.get([key])
    look.result = {"found": 2}
    assert known.get([key], refresh=True)[0] == {key: {"found": 2}}


def test_an_export_that_may_still_be_copied(make, export, look, later, monkeypatch):
    key = export()
    monkeypatch.setattr(details, "_SETTLED_SECONDS", 3600)
    known = make()
    known.get([key])
    later()
    known.get([key])
    assert look.seen == ["a", "a"]


def test_nothing_found_is_not_final(make, export, look, later):
    """That is also what it looks like if a drive is disconnected."""
    key = export()
    known = make()
    look.result = {}
    assert known.get([key])[0] == {key: {}}
    later()
    look.result = {"found": 1}
    assert known.get([key])[0] == {key: {"found": 1}}


def test_known_details_stay_if_an_export_cannot_be_read(make, export, look, later):
    key = export()
    known = make()
    known.get([key])
    look.result = OSError()
    assert known.get([key], refresh=True)[0] == {key: {"found": 1}}
    # Not again and again
    known.get([key], wait=False)
    assert look.seen == ["a", "a"]
    later()
    look.result = {"found": 2}
    assert known.get([key])[0] == {key: {"found": 2}}


def test_returns_what_is_known_without_waiting(make, export, look):
    a, b = export("a"), export("b")
    known = make()
    known.get([a])
    look.go_on.clear()
    assert known.get([a, b], wait=False) == ({a: {"found": 1}}, True)
    look.go_on.set()
    wait_for(
        lambda: known.get([a, b], wait=False)
        == (dict.fromkeys([a, b], {"found": 1}), False)
    )
    assert look.seen == ["a", "b"]


def test_what_somebody_waits_for_goes_first(make, export, look):
    keys = [export(name) for name in "abc"]
    known = make()
    look.go_on.clear()
    known.get(keys, wait=False)
    wait_for(lambda: look.seen)
    waiting = threading.Thread(target=known.get, args=([keys[2]],))
    waiting.start()
    wait_for(lambda: next(iter(known._waiting)) == keys[2])
    look.go_on.set()
    waiting.join(10)
    known.get(keys)
    assert look.seen == ["a", "c", "b"]


def test_stop_does_not_wait(make, export, look):
    key = export()
    known = make()
    look.go_on.clear()
    known.get([key], wait=False)
    wait_for(lambda: look.seen)
    start = time.monotonic()
    known.stop()
    assert time.monotonic() - start < 2


@pytest.mark.usefixtures("database")
class TestList:
    @pytest.fixture
    def slow(self, monkeypatch):
        """Make it wait before it looks into the photos and videos of an export."""
        go_on = threading.Event()
        describe = ExportFolder.describe

        def wait(self, path):
            assert go_on.wait(20)
            return describe(self, path)

        monkeypatch.setattr(ExportFolder, "describe", wait)
        yield go_on
        go_on.set()

    def test_shows_exports_right_away(self, make_manager, folders, slow):
        shutil.copytree(SAMPLES / MAC, folders.exports / MAC)
        manager = make_manager(messages=MessageFolder(folders.exports))
        (item,), checking = manager.look_at_exports(wait=False)
        assert checking and item["is_checking"] and item["name"] == MAC
        assert not item["can_process"] and item["messages"] is None
        slow.set()
        (item,), checking = wait_for(
            lambda: (found := manager.look_at_exports(wait=False))
            and not found[1]
            and found
        )
        assert not checking and not item["is_checking"]
        assert item["can_process"] and item["messages"]["estimated"] > 0
        assert ([item], False) == manager.look_at_exports()

    def test_known_exports_stay_usable(self, make_manager, folders, slow):
        shutil.copytree(SAMPLES / MAC, folders.exports / MAC)
        manager = make_manager(messages=MessageFolder(folders.exports))
        slow.set()
        before = manager.list_exports()
        slow.clear()
        assert manager.look_at_exports(refresh=True, wait=False) == (before, True)

    def test_import_only_waits_for_its_own_export(self, make_manager, folders, slow):
        for name in (MAC, "other"):
            shutil.copytree(SAMPLES / MAC, folders.exports / name)
        manager = make_manager(messages=MessageFolder(folders.exports))
        manager.look_at_exports(wait=False)
        slow.set()
        assert manager._find_messages(MAC).name == MAC
        assert manager._find_messages("missing") is None
