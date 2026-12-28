"""Exports are found as direct children of the folder, and sorted by platform."""

import os
import shutil

import pytest

import viewer.processors  # noqa: F401
from tests.fixtures.export_tree import copy_export_fixture
from tests.helpers.sample_exports import SAMPLES
from tests.helpers.snapchat_zips import make_export
from viewer.db.enums import Platform
from viewer.processors.google_chat import GoogleChatProcessor
from viewer.processors.imessage import IMessageProcessor
from viewer.processors.instagram import InstagramProcessor
from viewer.processors.registry import ProcessorRegistry
from viewer.processors.snapchat import SnapchatProcessor
from viewer.processors.types import NormalizedMessage

CASES = {
    "imessage": ("imessage", "mac_basic"),
    "google_chat": ("google_chat", "file_naming_patterns"),
    "instagram": ("instagram_messages", "current_format_doc_html"),
    "snapchat": ("snapchat_messages", "raw_conversation_id_map"),
}


@pytest.fixture
def registry():
    # Its own, as other tests replace processors of the global one
    registry = ProcessorRegistry()
    registry.register(Platform.IMESSAGE, IMessageProcessor())
    registry.register(Platform.GOOGLE_CHAT, GoogleChatProcessor())
    registry.register(Platform.INSTAGRAM, InstagramProcessor())
    registry.register(Platform.SNAPCHAT, SnapchatProcessor())
    return registry


def add(folder, platform, nested=False):
    target = folder / "Takeout" if nested else folder
    target.mkdir(parents=True)
    copy_export_fixture(*CASES[platform], target)
    return folder


def scan(registry, root):
    return {
        str(e.path.relative_to(root)): e.platform.value
        for e in registry.scan_import_directory(root)
    }


def test_direct_children(registry, tmp_path):
    for platform in CASES:
        add(tmp_path / f"{platform}-alexrivera-20240101", platform)
    assert scan(registry, tmp_path) == {
        f"{platform}-alexrivera-20240101": platform for platform in CASES
    }


def test_sorted_by_platform(registry, tmp_path):
    for platform in CASES:
        add(tmp_path / platform / "first", platform)
        add(tmp_path / platform / "second", platform)
    assert scan(registry, tmp_path) == {
        f"{platform}/{name}": platform
        for platform in CASES
        for name in ("first", "second")
    }


def test_both_layouts_together(registry, tmp_path):
    add(tmp_path / "imessage/old", "imessage")
    add(tmp_path / "imessage-new", "imessage")
    assert set(scan(registry, tmp_path)) == {"imessage/old", "imessage-new"}


def test_links_to_an_export_are_not_listed_again(registry, tmp_path):
    export = add(tmp_path / "imessage-mac", "imessage")
    (tmp_path / "imessage").mkdir()
    os.symlink(export, tmp_path / "imessage/link", target_is_directory=True)
    assert len(scan(registry, tmp_path)) == 1


def test_other_folders_are_left_out(registry, tmp_path):
    (tmp_path / "discord").mkdir()
    copy_export_fixture("discord", "raw_minimal", tmp_path / "discord")
    (tmp_path / "photos").mkdir()
    copy_export_fixture("google_photos", "takeout_basic", tmp_path / "photos")
    add(tmp_path / ".hidden", "imessage")
    (tmp_path / "file.txt").touch()
    assert scan(registry, tmp_path) == {}


@pytest.mark.parametrize("nested", [False, True])
def test_google_chat_with_and_without_takeout(registry, tmp_path, nested):
    sample = SAMPLES / "google-alexrivera-20251007"
    export = tmp_path / sample.name
    shutil.copytree(sample, export / "Takeout" if nested else export)
    (found,) = registry.scan_import_directory(tmp_path)
    assert found.path == export and found.estimated_messages
    assert found.me_identity is not None

    records = registry.get(Platform.GOOGLE_CHAT).extract(found.path)
    files = [
        a for r in records if isinstance(r, NormalizedMessage) for a in r.attachments
    ]
    assert any(file.exists() for file in files)


def test_takeouts_sorted_by_platform_keep_their_place(registry, tmp_path):
    """These were imported under these paths before."""
    add(tmp_path / "google_chat/Takeout", "google_chat")
    assert set(scan(registry, tmp_path)) == {"google_chat/Takeout"}


def test_several_takeouts_in_a_folder_are_all_found(registry, tmp_path):
    add(tmp_path / "my accounts/Takeout", "google_chat")
    add(tmp_path / "my accounts/Takeout 2", "google_chat")
    assert set(scan(registry, tmp_path)) == {
        "my accounts/Takeout",
        "my accounts/Takeout 2",
    }


@pytest.mark.parametrize("folder", ["", "snapchat"])
def test_snapchat_zips(registry, tmp_path, folder):
    make_export(tmp_path / folder / "snapchat-alexrivera")
    make_export(tmp_path / folder / "snapchat-only-memories", messages=False)
    ((path, platform),) = scan(registry, tmp_path).items()
    assert (path.split("/")[-1], platform) == ("snapchat-alexrivera", "snapchat")


@pytest.mark.parametrize("folder", ["", "snapchat"])
def test_snapchat_folders(registry, tmp_path, folder):
    """Memories can be next to messages, or an export of their own."""
    both = add(tmp_path / folder / "snapchat-both", "snapchat")
    alone = tmp_path / folder / "snapchat-only-memories"
    alone.mkdir()
    copy_export_fixture("snapchat_memories", "memories_basic", alone)
    memories = alone if not (alone / "memories").is_dir() else alone / "memories"
    (both / "memories").mkdir()
    for item in memories.iterdir():
        os.symlink(item, both / "memories" / item.name)
    ((path, platform),) = scan(registry, tmp_path).items()
    assert (path.split("/")[-1], platform) == ("snapchat-both", "snapchat")


def test_folder_that_cannot_be_read(registry, tmp_path, monkeypatch):
    add(tmp_path / "imessage-mac", "imessage")
    (tmp_path / "locked").mkdir()
    original = type(tmp_path).iterdir

    def iterdir(path):
        if path.name == "locked":
            raise PermissionError
        return original(path)

    monkeypatch.setattr(type(tmp_path), "iterdir", iterdir)
    assert set(scan(registry, tmp_path)) == {"imessage-mac"}
