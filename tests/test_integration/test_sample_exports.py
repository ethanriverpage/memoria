"""The copies of the sample exports for test runs."""

import json
import shutil

import pytest

from tests.helpers.cli_runs import run
from tests.helpers.sample_exports import SAMPLES, copy_sample_exports

DISCORD = "discord-alexrivera-20251204"


def _links(folder):
    text = "".join(p.read_text() for p in sorted(folder.rglob("messages.json")))
    decoder, links = json.JSONDecoder(), []
    while text.strip():
        messages, end = decoder.raw_decode(text.lstrip())
        text = text.lstrip()[end:]
        for message in messages:
            links += message["Attachments"].split()
    return links


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("exiftool") is None, reason="needs exiftool")
def test_discord_sample_does_not_need_the_network(tmp_path):
    before = _links(SAMPLES / DISCORD)
    exports = copy_sample_exports(tmp_path / "in", [DISCORD])
    after = _links(exports / DISCORD)
    assert len(after) == len(before) > 0
    assert all(link.startswith("file:///") for link in after)
    assert _links(SAMPLES / DISCORD) == before  # The original stays as it is

    code, events, _, output = run(
        tmp_path,
        str(exports / DISCORD),
        # Any connection would fail
        HTTPS_PROXY="http://127.0.0.1:9",
        HTTP_PROXY="http://127.0.0.1:9",
    )
    assert code == 0, output[-3000:]
    (finished,) = [e for e in events if e["type"] == "processor_finished"]
    assert finished["files"]["failed"] == 0
    assert finished["files"]["succeeded"] > 0
    assert not list((tmp_path / "out").rglob("failure-report*.json"))
