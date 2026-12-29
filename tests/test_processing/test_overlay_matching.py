"""Choosing overlays for videos of Snapchat messages after the processing."""

import json
import shutil
import subprocess

import pytest
from PIL import Image

from common.files.written import RECORD_NAME
from processors.snapchat_messages import matching
from processors.snapchat_messages.matching import MatchError, apply_matches, find_cases
from processors.snapchat_messages.processor import SnapchatMessagesProcessor
from tests.helpers.snapchat_overlays import make_unclear_export

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("exiftool")),
    reason="needs ffmpeg and exiftool",
)


@pytest.fixture(scope="module")
def processed(tmp_path_factory):
    root = tmp_path_factory.mktemp("unclear")
    export = make_unclear_export(root / "exports")
    cache = SnapchatMessagesProcessor.preprocess(str(export), str(root / "cache"))
    assert SnapchatMessagesProcessor.process(
        cache, str(root / "run/Snapchat/alexrivera")
    )
    return root / "run"


@pytest.fixture
def run(processed, tmp_path):
    return shutil.copytree(processed, tmp_path / "run")


@pytest.fixture
def output(run):
    return run / "Snapchat/alexrivera/messages"


def names(output):
    return sorted(p.name for p in output.iterdir() if p.is_file() and p.name[0] != ".")


def probe(path):
    command = ["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format"]
    result = subprocess.run([*command, str(path)], capture_output=True, check=True)
    return json.loads(result.stdout)


def video_name(path):
    tags = {k.lower(): v for k, v in probe(path)["format"]["tags"].items()}
    return tags["original_filename"], tags


def order(paths, *endings):
    return [next(i for i, p in enumerate(paths) if e in p.name) for e in endings]


def test_finds_what_can_be_decided(run):
    cases = find_cases(run)
    counts = [(len(c.videos), len(c.overlays), len(c.folders)) for c in cases]
    # The second one was sent to two chats at once
    assert counts == [(2, 2, 1), (2, 1, 2), (1, 2, 1)]
    assert [m["conversation_id"] for m in cases[1].messages][0] == "carl"
    assert {c.username for c in cases} == {"alexrivera"}


def test_the_new_video_replaces_the_plain_one(run, output):
    before = names(output)
    case = find_cases(run)[0]
    made = apply_matches(case, [1, 0])

    stems = {p.stem for p in made}
    assert stems == {"snap-alexrivera-msgs-20240301", "snap-alexrivera-msgs-20240301_2"}
    kept = [n for n in before if "20240301" not in n]
    assert names(output) == sorted(kept + [p.name for p in made])
    for path, video in zip(made, case.videos):
        name, tags = video_name(path)
        assert name == video.name
        assert "Look at this" in str(tags)
        # With the overlay, and without it
        kinds = [s["codec_type"] for s in probe(path)["streams"]]
        assert kinds.count("video") == 2
    assert len(find_cases(run)) == 2
    assert not case.folders[0].exists()


def test_a_video_without_overlay_stays_as_it_is(run, output):
    case = find_cases(run)[1]
    chosen = [None, None]
    chosen[order(case.videos, "VIDEO0006")[0]] = 0
    (made,) = apply_matches(case, chosen)
    name, tags = video_name(made)
    assert "VIDEO0006" in name
    # Both chats are in the description, as they are without a choice
    assert "carl" in str(tags) and "Hiking" in str(tags)
    assert len([n for n in names(output) if "20240402" in n]) == 2
    assert not any(folder.exists() for folder in case.folders)


def test_one_overlay_on_several_videos(run, output):
    case = find_cases(run)[1]
    made = apply_matches(case, [0, 0])
    assert {video_name(p)[0] for p in made} == {v.name for v in case.videos}
    found = [n for n in names(output) if "20240402" in n]
    assert found == sorted(p.name for p in made) and len(found) == 2


def test_one_overlay_on_the_same_file_twice(run, output):
    """The new videos would be the same too, so there is one of them."""
    case = find_cases(run)[1]
    plain = [n for n in names(output) if "20240402" in n]
    shutil.copyfile(case.videos[0], case.videos[1])
    made = apply_matches(case, [0, 0])
    assert len(set(made)) == 1 and made[0].is_file()
    # The video that is no longer in the case is still there
    left = [n for n in names(output) if "20240402" in n]
    assert len(left) == 2 and len(set(left) & set(plain)) == 1


def test_blank_overlays_are_left_out(run):
    case = find_cases(run)[0]
    blank = Image.new("RGBA", (180, 320), (255, 255, 255, 0))
    blank.save(case.overlays[0])
    assert find_cases(run)[0].overlays == case.overlays[1:]
    blank.save(case.overlays[1])
    assert len(find_cases(run)) == 2
    case.overlays[1].write_bytes(b"damaged")  # Has to be shown as damaged
    assert find_cases(run)[0].overlays == case.overlays[1:]


def test_nothing_to_add_only_deletes_the_case(run, output):
    before = names(output)
    for case in find_cases(run):
        assert apply_matches(case, [None] * len(case.videos)) == []
    assert names(output) == before
    assert not (output / "issues/needs_matching").exists()


def test_a_failure_changes_nothing(run, output, monkeypatch):
    case = find_cases(run)[0]
    before = sorted(run.rglob("*"))
    record = (output / RECORD_NAME).read_text()
    case.overlays[1].write_bytes(b"damaged")
    with pytest.raises(MatchError):
        apply_matches(case, [0, 1])
    monkeypatch.setattr(matching, "embed_video_overlay", lambda *args: False)
    with pytest.raises(MatchError):
        apply_matches(case, [0, None])
    assert sorted(run.rglob("*")) == before
    assert (output / RECORD_NAME).read_text() == record


def test_output_of_older_versions(run, output):
    (output / RECORD_NAME).unlink()
    for path in output.rglob("match_info.json"):
        info = json.loads(path.read_text())
        info["export_username"] = "unknown"
        for video in info["media_files"]:
            del video["message"]
        path.write_text(json.dumps(info))
    before = names(output)
    case = find_cases(run)[1]
    made = apply_matches(case, [0, None])
    assert made[0].name.startswith("snap-alexrivera-msgs-20240402")
    assert len(names(output)) == len(before)
    tags = str(video_name(made[0])[1])
    assert "carl" in tags and "Hiking" in tags and "unknown" not in tags


def test_other_files_are_kept_if_the_plain_video_is_gone(run, output):
    case = find_cases(run)[2]
    (output / "snap-alexrivera-msgs-20240503.mp4").unlink()
    taken = output / "snap-alexrivera-msgs-20240503.mkv"
    taken.write_bytes(b"something else")
    (made,) = apply_matches(case, [0])
    assert made.name == "snap-alexrivera-msgs-20240503_2.mkv"
    assert taken.read_bytes() == b"something else"


def test_the_same_video_sent_again_is_kept(run, output):
    """Two equal files of one day: nobody knows which one belongs to the case."""
    case = find_cases(run)[2]
    plain = output / "snap-alexrivera-msgs-20240503.mp4"
    copy = shutil.copy(plain, output / "snap-alexrivera-msgs-20240503_2.mp4")
    with (output / RECORD_NAME).open("a") as f:
        lines = (output / RECORD_NAME).read_text().splitlines()
        entry = next(json.loads(x) for x in lines if plain.name in x)
        f.write(json.dumps({**entry, "name": copy.name}) + "\n")
    apply_matches(case, [0])
    assert plain.exists() and copy.exists()


@pytest.mark.parametrize("name", ["../../../secret.mp4", "/etc/hosts", "link.mp4", ""])
def test_never_leaves_the_folder_of_the_case(run, output, name):
    (output / "secret.mp4").write_bytes(b"secret")
    case = find_cases(run)[2]
    (case.folders[0] / "media/link.mp4").symlink_to(output / "secret.mp4")
    path = case.folders[0] / "match_info.json"
    info = json.loads(path.read_text())
    info["media_files"][0]["filename"] = name
    path.write_text(json.dumps(info))
    assert len(find_cases(run)) == 2


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"media_files": 3}'])
def test_damaged_cases_are_left_out(run, text):
    path = find_cases(run)[0].folders[0] / "match_info.json"
    path.write_text(text)
    assert len(find_cases(run)) == 2
