"""An Immich server for tests, with a command line tool that uploads to it.

It behaves like Immich 2.7 where that matters here:
- A file is an asset once per account, by SHA-1. Assets in the trash count too.
- The command line tool adds new and existing files to the album, and exits with 0
  even if files could not be uploaded.
- It leaves out what matches the last --ignore, and ignores the ones before.
- The photo and the video of a Live Photo are paired by their content ID, whichever
  comes first. The video is then hidden and leaves its albums.
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

KEY = "FAKE-SECRET-KEY"

CLI = '''#!{python}
import http.client, json, os, sys
from urllib.parse import quote, urlsplit
sys.path.insert(0, {root!r})
from tests.helpers.globs import is_left_out
args = sys.argv[1:]
if args[0] != "upload":
    sys.exit(0)
if os.environ.get("FAKE_IMMICH_SHOWS_ALL"):
    print(args, dict(os.environ), flush=True)
    print(args, dict(os.environ), file=sys.stderr, flush=True)
with open({log!r}, "a") as log:
    log.write(json.dumps(args) + "\\n")
album = args[args.index("-A") + 1] if "-A" in args else None
ignored = [args[i + 1] for i, a in enumerate(args) if a == "--ignore"]
url = urlsplit(os.environ["IMMICH_INSTANCE_URL"])
server = http.client.HTTPConnection(url.netloc)
def call(method, path, body, **headers):
    headers["x-api-key"] = os.environ["IMMICH_API_KEY"]
    server.request(method, "/api" + path, body, headers)
    answer = server.getresponse()
    data = answer.read()
    return json.loads(data) if answer.status < 300 else None
ids = []
for folder, _, names in os.walk(args[-1], followlinks=True):
    for name in sorted(names):
        relative = os.path.relpath(os.path.join(folder, name), args[-1])
        if is_left_out(relative, ignored):
            continue
        if not name.lower().endswith({extensions!r}):
            continue
        with open(os.path.join(folder, name), "rb") as f:
            asset = call("POST", "/assets", f.read(), name=quote(name))
        if asset:
            ids.append(asset["id"])
        else:
            print("failed", name)
if ids and album:
    albums = {{a["albumName"]: a for a in call("GET", "/albums", None)}}
    found = albums.get(album) or call("POST", "/albums", json.dumps({{"albumName": album}}))
    call("PUT", "/albums/" + found["id"] + "/assets", json.dumps({{"ids": ids}}))
'''

IMAGES = [".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".tiff", ".bmp"]
VIDEOS = [".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v"]


class FakeImmich:
    """The server. Use it in a with block."""

    def __init__(self, folder: Path, live_photos: bool = False, user: str = ""):
        self.assets: dict = {}
        self._by_checksum: dict = {}
        self.albums: dict = {}
        self.tags: dict = {}
        self.requests: list = []
        self.user = user or str(uuid.uuid4())
        self.live_photos = live_photos
        self.reads_details = False  # Read descriptions and dates, as Immich does
        self.trash = True
        self.permissions = ["all"]  # Of the key. None if the version doesn't tell
        self.fail = lambda method, path: None  # Returns a status to answer with
        self.uploads_left = None  # Further uploads fail
        self.new_albums = False  # Leave the assets out of albums, as Immich 3 does
        self.lock = threading.RLock()
        self._log = folder / "immich-calls.jsonl"
        self._bin = folder / "immich-bin"
        self._bin.mkdir(exist_ok=True)
        (self._bin / "immich").write_text(
            CLI.format(
                python=sys.executable,
                root=str(Path(__file__).resolve().parents[2]),
                log=str(self._log),
                extensions=tuple(IMAGES + VIDEOS),
            )
        )
        (self._bin / "immich").chmod(0o755)

    def __enter__(self) -> "FakeImmich":
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        self._server.daemon_threads = True
        self._server.handle_error = lambda *_: None  # Tests kill programs that ask
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        self._server.shutdown()
        self._server.server_close()

    def environment(self) -> dict:
        return {
            "PATH": f"{self._bin}{os.pathsep}{os.environ['PATH']}",
            "IMMICH_INSTANCE_URL": self.url,
            "IMMICH_API_KEY": KEY,
        }

    # What tests look at

    @property
    def commands(self) -> list:
        """Arguments of every upload command."""
        if not self._log.exists():
            return []
        return [json.loads(line) for line in self._log.read_text().splitlines()]

    def names(self) -> list:
        return sorted(a["name"] for a in self.assets.values())

    def album(self, name: str) -> set:
        """Asset IDs in an album. There must be one album with the name."""
        (album,) = [a for a in self.albums.values() if a["name"] == name]
        return album["assets"]

    def tagged(self, name: str) -> set:
        return next((t["assets"] for t in self.tags.values() if t["name"] == name), set())

    def find(self, name: str) -> dict:
        (asset,) = [a for a in self.assets.values() if a["name"] == name]
        return asset

    def remove(self, name: str) -> None:
        """Delete an asset for good."""
        asset_id = self.find(name)["id"]
        del self.assets[asset_id]
        for album in self.albums.values():
            album["assets"].discard(asset_id)

    def writes(self) -> list:
        """Requests that could change something."""
        reads = ("/assets/bulk-upload-check", "/search/metadata")
        return [r for r in self.requests if r[0] != "GET" and r[1] not in reads]

    def count(self, method: str, path: str) -> int:
        return Counter(self.requests)[(method, path)]

    # What the server does

    def upload(self, name: str, data: bytes) -> dict:
        sha1 = base64.b64encode(hashlib.sha1(data).digest()).decode()
        with self.lock:
            known = self.assets.get(self._by_checksum.get(sha1))
            if known:
                return known
            if self.uploads_left is not None:
                if self.uploads_left <= 0:
                    raise OSError("no space")
                self.uploads_left -= 1
            asset = {
                "id": str(uuid.uuid4()),
                "name": name,
                "checksum": sha1,
                "isTrashed": False,
                "visibility": "timeline",
                "livePhotoVideoId": None,
                "content_id": _content_id(name, data) if self.live_photos else None,
            }
            if self.reads_details:
                asset.update(_details(name, data))
            self.assets[asset["id"]] = asset
            self._by_checksum[sha1] = asset["id"]
            self._pair(asset)
            return asset

    def _pair(self, asset: dict) -> None:
        if not asset["content_id"]:
            return
        is_video = asset["name"].lower().endswith(tuple(VIDEOS))
        for other in self.assets.values():
            if other["content_id"] == asset["content_id"] and is_video != other[
                "name"
            ].lower().endswith(tuple(VIDEOS)):
                photo, video = (other, asset) if is_video else (asset, other)
                photo["livePhotoVideoId"] = video["id"]
                video["visibility"] = "hidden"
                for album in self.albums.values():
                    album["assets"].discard(video["id"])
                return

    def answer(self, method: str, path: str, body: bytes, headers) -> tuple:
        parts = path.strip("/").split("/")
        is_file = (method, path) == ("POST", "/assets")
        data = json.loads(body) if body and not is_file else {}
        with self.lock:
            if (method, path) == ("GET", "/users/me"):
                return 200, {"id": self.user}
            if (method, path) == ("GET", "/api-keys/me") and self.permissions is not None:
                return 200, {"id": "key", "permissions": self.permissions}
            if (method, path) == ("GET", "/server/version"):
                return 200, {"major": 2}
            if (method, path) == ("GET", "/server/media-types"):
                return 200, {"image": IMAGES, "video": VIDEOS, "sidecar": [".xmp"]}
            if (method, path) == ("POST", "/assets"):
                return 201, self.upload(unquote(headers["name"]), body)
            if (method, path) == ("POST", "/assets/bulk-upload-check"):
                assert len(data["assets"]) <= 500
                by_sum = {a["checksum"]: a for a in self.assets.values()}
                return 200, {
                    "results": [_check(a["id"], by_sum.get(a["checksum"])) for a in data["assets"]]
                }
            if (method, path) == ("GET", "/server/features"):
                return 200, {"trash": self.trash}
            if (method, path) == ("DELETE", "/assets"):
                assert data["force"] is False
                for i in data["ids"]:
                    self.assets[i]["isTrashed"] = True
                return 204, {}
            if method == "GET" and parts[0] == "assets":
                asset = self.assets.get(parts[1])
                return (200, asset) if asset else (400, {"message": "Not found"})
            if method == "PUT" and parts[0] == "assets":
                asset = self.assets.get(parts[1])
                if not asset:
                    return 400, {"message": "Not found"}
                self._update(asset, data)
                return 200, asset
            if (method, path) == ("POST", "/search/metadata"):
                assets = [a for i in data["albumIds"] for a in self.albums[i]["assets"]]
                start = (data["page"] - 1) * data["size"]
                end = start + data["size"]
                more = str(data["page"] + 1) if end < len(assets) else None
                items = [self.assets[i] for i in sorted(assets)[start:end]]
                return 200, {"assets": {"items": items, "nextPage": more}}
            if method == "GET" and path.startswith("/albums?assetId="):
                asset_id = path.partition("=")[2]
                return 200, [
                    {"id": i} for i, a in self.albums.items() if asset_id in a["assets"]
                ]
            if parts[0] == "albums":
                return self._albums(method, parts, data)
            if parts[0] == "tags":
                return self._tags(method, parts, data)
        return 404, {}

    @staticmethod
    def _update(asset: dict, data: dict) -> None:
        if "description" in data:
            # Immich removes the space around it
            data = {**data, "description": data["description"].strip()}
        asset.setdefault("exifInfo", {}).update(data)
        if "dateTimeOriginal" in data:
            asset["localDateTime"] = data["dateTimeOriginal"][:19] + ".000Z"

    def _albums(self, method: str, parts: list, data: dict) -> tuple:
        if method == "GET" and len(parts) == 1:
            return 200, [
                {"id": i, "albumName": a["name"], "assetCount": len(a["assets"])}
                for i, a in self.albums.items()
            ]
        if method == "POST":
            album_id = str(uuid.uuid4())
            self.albums[album_id] = {"name": data["albumName"], "assets": set()}
            return 201, {"id": album_id, "albumName": data["albumName"]}
        assets = self.albums[parts[1]]["assets"]
        if method == "GET" and self.new_albums:
            return 200, {"id": parts[1], "assetCount": len(assets)}
        if method == "GET":
            return 200, {"id": parts[1], "assets": [self.assets[i] for i in assets]}
        return 200, self._add(assets, data["ids"])

    def _tags(self, method: str, parts: list, data: dict) -> tuple:
        if method == "GET":
            return 200, [
                {"id": i, "name": t["name"], "color": t["color"]}
                for i, t in self.tags.items()
            ]
        if method == "POST":
            tag_id = str(uuid.uuid4())
            self.tags[tag_id] = {**data, "assets": set()}
            return 201, {"id": tag_id, **data}
        return 200, self._add(self.tags[parts[1]]["assets"], data["ids"])

    def _add(self, assets: set, ids: list) -> list:
        results = []
        for i in ids:
            error = "duplicate" if i in assets else None
            if i not in self.assets:
                error = "no_permission"
            if not error:
                assets.add(i)
            results.append({"id": i, "success": not error, **({"error": error} if error else {})})
        return results


def _check(key: str, asset) -> dict:
    if not asset:
        return {"id": key, "action": "accept"}
    return {
        "id": key,
        "action": "reject",
        "reason": "duplicate",
        "assetId": asset["id"],
        "isTrashed": asset["isTrashed"],
    }


def _content_id(name: str, data: bytes):
    with tempfile.NamedTemporaryFile(suffix=Path(name).suffix) as f:
        f.write(data)
        f.flush()
        done = subprocess.run(
            ["exiftool", "-s3", "-ContentIdentifier", f.name],
            capture_output=True,
            text=True,
            check=False,
        )
    return done.stdout.strip() or None


def _details(name: str, data: bytes) -> dict:
    with tempfile.NamedTemporaryFile(suffix=Path(name).suffix) as f:
        f.write(data)
        f.flush()
        tags = ["-ImageDescription", "-Description", "-DateTimeOriginal", "-CreateDate"]
        tags += ["-ImageWidth", "-GPSLatitude", "-Orientation"]
        done = subprocess.run(
            ["exiftool", "-j", "-n", *tags, f.name], capture_output=True, check=False
        )
    found = json.loads(done.stdout)[0]
    taken = found.get("DateTimeOriginal") or found.get("CreateDate") or "2000:01:01 00:00:00"
    time = taken[:10].replace(":", "-") + "T" + taken[11:19]
    return {
        "localDateTime": time + ".000Z",
        "exifInfo": {
            "exifImageWidth": found.get("ImageWidth"),
            "description": found.get("ImageDescription") or found.get("Description") or "",
            "dateTimeOriginal": time + "+00:00",
            "latitude": found.get("GPSLatitude"),
            "orientation": found.get("Orientation"),
        },
    }


def _handler(immich: FakeImmich):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def _handle(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(size)
            if len(body) < size:  # The sender was killed. Immich doesn't keep half a file
                self.close_connection = True
                return
            path = self.path.removeprefix("/api")
            immich.requests.append((self.command, path))
            status = immich.fail(self.command, path)
            answer = {"message": "failed"}
            key = self.headers.get("x-api-key")
            if key != KEY and (key or path != "/server/version"):  # That is public
                status = 401
            if status == "drop":
                self.close_connection = True
                return
            if status is None:
                try:
                    status, answer = immich.answer(self.command, path, body, self.headers)
                except OSError:
                    status = 507
            data = json.dumps(answer).encode()
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/sign-in")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle

        def log_message(self, *_) -> None:
            pass

    return Handler
