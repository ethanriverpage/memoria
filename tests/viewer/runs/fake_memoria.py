"""Stands in for memoria.py. The file "mode" in the export says what to do."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from common.runs.events import JsonlEvents  # noqa: E402

WORKER = """
import signal, sys, time
sys.path.insert(0, sys.argv[1])
from common.runs.events import JsonlEvents
if sys.argv[4] == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
signal.signal(signal.SIGINT, signal.SIG_IGN)
events = JsonlEvents(sys.argv[2], sys.argv[3])
while True:
    events.emit("progress", export="x", processor="P", step="process",
                action="Working", done=1, total=None)
    time.sleep(0.05)
"""


def upload_only(args) -> int:
    """The file "upload-mode" in the output says what to do."""
    assert "-o" not in args and "--skip-upload" not in args
    assert "--skip-uploaded" in args
    output = Path(args[1])
    mode = output / "upload-mode"
    mode = mode.read_text() if mode.exists() else "ok"
    events = JsonlEvents(args[args.index("--events-file") + 1], os.environ["MEMORIA_RUN_ID"])
    events.emit("run_started", mode="upload_only", exports=[output.name], upload=True)
    events.emit("upload_started", album="iMessage/x", processor=None, files=1)
    while mode == "slow" and not (output / "continue").exists():
        time.sleep(0.05)
    status = "failed" if mode == "fails" else "succeeded"
    events.emit("upload_finished", album="iMessage/x", processor=None, status=status)
    failed = int(mode == "fails")
    events.emit("run_finished", status=status, reason=None, uploads_failed=failed)
    return failed


COUNTS = ("found", "missing", "in_trash", "unsupported", "unreadable", "not_in_album")


def check_uploaded(args) -> int:
    """The file "check-mode" in the output says what to do, or how many are missing."""
    assert not {"-o", "-v", "--skip-upload", "--skip-uploaded"} & set(args)
    output = Path(args[1])
    mode = output / "check-mode"
    mode = mode.read_text() if mode.exists() else "0"
    if mode == "no-events":
        return 2
    events = JsonlEvents(args[args.index("--events-file") + 1], os.environ["MEMORIA_RUN_ID"])
    events.emit("run_started", mode="check_uploaded", exports=[], upload=False)
    if mode == "crash":
        os._exit(1)
    who = {"export": None, "processor": None}
    try:
        while mode == "slow" and not (output / "continue").exists():
            events.emit("progress", **who, step="Upload", action="Looking", done=1, total=3)
            time.sleep(0.05)
    except KeyboardInterrupt:
        events.emit("run_finished", status="interrupted", reason=None)
        return 130
    result = {"output": output.name, "status": "complete", "reason": None}
    if mode == "unavailable":
        result |= {"status": "unchecked", "reason": "immich_unavailable"}
    else:
        missing = int(mode) if mode.isdigit() else 0
        result |= dict.fromkeys(COUNTS, 0) | {"files": 3, "found": 3 - missing}
        result |= {"missing": missing, "status": "missing" if missing else "complete"}
    if result["status"] != "unchecked":
        missing = [f"iMessage/x/messages/{i}.jpg" for i in range(result["missing"])]
        names = {"missing": missing, "unreadable": [], "not_in_album": []}
        path = Path(args[args.index("--check-names") + 1])
        path.write_text(json.dumps({output.name: names}))
    events.emit("output_checked", **result)
    failed = result["status"] != "complete"
    events.emit("run_finished", status="failed" if failed else "succeeded", reason=None)
    return int(failed)


def find_copies(args) -> int:
    """The file "copies-mode" in the output says what to do, or how many there are."""
    assert not {"-o", "-v", "--skip-upload", "--skip-uploaded", "--check-names"} & set(args)
    output = Path(args[1])
    mode = output / "copies-mode"
    mode = mode.read_text() if mode.exists() else "3"
    events = JsonlEvents(args[args.index("--events-file") + 1], os.environ["MEMORIA_RUN_ID"])
    events.emit("run_started", mode="find_copies", exports=[], upload=False)
    if mode == "crash":
        os._exit(1)
    who = {"export": None, "processor": None}
    try:
        while mode == "slow" and not (output / "continue").exists():
            events.emit("progress", **who, step="Upload", action="Looking", done=1, total=3)
            time.sleep(0.05)
    except KeyboardInterrupt:
        events.emit("run_finished", status="interrupted", reason=None)
        return 130
    if mode in ("trash_off", "immich_unavailable"):
        events.emit("run_finished", status="failed", reason=mode)
        return 1
    extra = int(mode) if mode.isdigit() else 3
    expected = None
    if "--move-to-trash" in args:
        expected = int(args[args.index("--move-to-trash") + 1])
    changed = expected is not None and expected != extra
    moved = 0 if expected is None or changed else extra - (mode == "partly")
    left = {"other_time": 2, "live_photo": 0, "marked": 1, "other_details": 0, "not_ready": 0}
    events.emit("copies_found", files=9, in_immich=8, extra=extra, moved=moved, left=left)
    failed = changed or (expected is not None and moved < extra)
    events.emit(
        "run_finished",
        status="failed" if failed else "succeeded",
        reason="copies_changed" if changed else None,
    )
    return int(failed)


def main() -> int:
    args = sys.argv[1:]
    if args[0] == "--find-copies":
        return find_copies(args)
    if args[0] == "--check-uploaded":
        return check_uploaded(args)
    if args[0] == "--upload-only":
        return upload_only(args)
    export = Path(args[1] if args[0] == "--originals" else args[0])
    if args[0] == "--originals":
        export = sorted(export.iterdir())[0]
    mode = (export / "mode").read_text().strip()
    path = args[args.index("--events-file") + 1]
    run_id = os.environ["MEMORIA_RUN_ID"]
    events = JsonlEvents(path, run_id)
    upload = "--skip-upload" not in args
    if mode == "no-events":
        return 2
    if mode == "logs":
        Path("logs").mkdir()
        log = Path("logs", f"{run_id}_20260101_000000.memoria.log")
        lines = [
            f"10:00:00 - x.y - INFO - Export {export} to {os.environ.get('IMMICH_API_KEY')}",
            "10:00:01 - x.y - ERROR - ffmpeg failed",
            "  comment : SECRET",
            "  more : SECRET",
            "10:00:02 - x.y - DEBUG - Pass 3 command: ffmpeg -metadata comment=SECRET",
        ]
        log.write_text("\n".join(lines) + "\n")

    def finish(status="succeeded", **fields):
        values = {"reason": None, "uploads_failed": 0, "uploads_succeeded": 0}
        events.emit("run_finished", status=status, **{**values, **fields})

    who = {"export": export.name, "processor": "P"}
    events.emit("run_started", exports=[export.name], upload=upload)
    events.emit("processor_started", **who)
    output = Path(args[args.index("-o") + 1])
    (output / "file.jpg").write_text("x")
    if upload:
        (output / "iMessage/x/messages").mkdir(parents=True)
        (output / "iMessage/x/messages/file.jpg").write_text("x")
    if mode == "set-aside":
        issues = output / "iMessage/x/messages/issues"
        issues.mkdir(parents=True)
        entry = {"file_path": "/x/a", "context": {"moved_to": "b"}}
        report = {"processor_name": "P", "failed_processing": [entry]}
        report["export_directory"] = "/x"
        (issues / "failure-report.json").write_text(json.dumps(report))
    if mode == "lost-files":
        issues = output / "Google/me/issues"
        issues.mkdir(parents=True)
        report = {
            "processor_name": "Google",
            "export_directory": str(export),
            "not_accounted_for": [
                {"file_path": str(export / name), "reason": "Not accounted for"}
                for name in ("a.jpg", "b.jpg")
            ],
        }
        (issues / "failure-report__check_x.json").write_text(json.dumps(report))
        events.emit(
            "export_checked",
            exports=[export.name],
            status="incomplete",
            unaccounted=2,
            unreadable_folders=1,
            left_out={"thumbnail": 3},
        )
    if mode == "crash":
        os._exit(1)
    if mode == "foreign":
        other = JsonlEvents(path, "run_000000000000")
        other.emit("warning", code="other-run", message="")
        other.emit("run_finished", status="failed")
    if mode.startswith("workers"):
        kind = "stubborn" if "stubborn" in mode else "polite"
        root = str(Path(__file__).resolve().parents[3])
        for _ in range(2):
            subprocess.Popen(
                [sys.executable, "-c", WORKER, root, path, run_id, kind],
            )
        if "orphans" in mode:
            time.sleep(0.5)
            os.kill(os.getpid(), signal.SIGKILL)
    if mode == "stubborn":
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    if mode in ("slow", "stubborn") or mode.startswith("workers"):
        try:
            while not (export / "continue").exists():
                events.emit(
                    "progress", **who, step="process", action="A", done=1, total=3
                )
                time.sleep(0.05)
        except KeyboardInterrupt:
            finish("interrupted")
            return 0  # As memoria can do
    files = {"succeeded": 3, "failed": 0, "total": 3} if mode == "set-aside" else None
    events.emit("processor_finished", **who, status="succeeded", files=files)
    failed = 0
    if upload:
        failed = int(mode == "upload-fails")
        events.emit("upload_started", album="A", processor="P", files=1)
        status = "failed" if failed else "succeeded"
        events.emit("upload_finished", album="A", processor="P", status=status)
    finish(
        "failed" if mode == "fails" else "succeeded",
        uploads_failed=failed,
        uploads_succeeded=int(upload) - failed,
    )
    if mode == "foreign":
        events.emit("warning", code="too-late", message="")
    return int(mode == "fails")


if __name__ == "__main__":
    sys.exit(main())
