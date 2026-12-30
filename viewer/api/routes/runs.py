"""Endpoints for starting runs of memoria and following them."""

from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from viewer.runs import store as states
from viewer.runs.manager import OLDER_OUTPUT, RunError, RunManager, RunsOff

router = APIRouter(prefix="/api/runs")


NOT_STARTED = RunsOff(
    "NOT_AVAILABLE",
    "Runs are only available if the site is started with memoria serve.",
)


def handle_run_error(request: Request, error: Exception) -> JSONResponse:
    """Answer a request that can't be done. Belongs to every app with this router."""
    assert isinstance(error, RunError)
    details = {"code": error.code, "message": str(error), "details": {}}
    return JSONResponse({"detail": {"error": details}}, error.status)


def _runs(request: Request) -> Union[RunManager, RunsOff]:
    return getattr(request.app.state, "runs", NOT_STARTED)


def _manager(runs: Annotated[Any, Depends(_runs)]) -> RunManager:
    if isinstance(runs, RunsOff):
        raise RunError(503, runs.code, runs.message)
    return runs


def _manager_with_exports(
    runs: Annotated[RunManager, Depends(_manager)],
) -> RunManager:
    if not runs.is_available():
        raise RunError(
            503,
            "EXPORTS_MISSING",
            "The exports folder can't be found. Check that its drive is connected.",
        )
    return runs


Manager = Annotated[RunManager, Depends(_manager)]
ManagerWithExports = Annotated[RunManager, Depends(_manager_with_exports)]
RunId = Annotated[str, Path(pattern=r"^run_[0-9a-f]{12}$")]
RunOrOlder = Annotated[str, Path(pattern=rf"^(run_[0-9a-f]{{12}}|{OLDER_OUTPUT})$")]
CaseId = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]
Position = Annotated[int, Path(ge=0, le=9999)]
Limit = Annotated[int, Query(ge=1, le=1000)]
Offset = Annotated[int, Query(ge=0, le=2**62)]


class StartRunRequest(BaseModel):
    """Names of exports, never paths."""

    model_config = ConfigDict(extra="forbid")

    exports: List[Annotated[StrictStr, Field(max_length=255)]] = Field(max_length=1000)
    messages: StrictBool = False
    process: StrictBool = True
    upload: StrictBool = False
    replace_messages: StrictBool = False


class MatchOverlaysRequest(BaseModel):
    """For each video, the position of its overlay, or null if it has none."""

    model_config = ConfigDict(extra="forbid")

    overlays: List[Optional[Annotated[StrictInt, Field(ge=0)]]] = Field(max_length=1000)


class MoveCopiesRequest(BaseModel):
    """The number of copies that the user confirmed."""

    model_config = ConfigDict(extra="forbid")

    expected: Annotated[StrictInt, Field(ge=1, le=2**31)]


@router.get("/status")
def status(runs: Annotated[Any, Depends(_runs)]) -> Dict[str, Any]:
    """Say whether exports can be processed, and why not. free_space is in bytes.

    messages says whether messages can be added, whether that is going on, and has a
    version that changes when it is over.
    """
    if isinstance(runs, RunsOff):
        return {
            "enabled": False,
            "reason": runs.code,
            "message": runs.message,
            "immich_configured": False,
            "free_space": None,
            "messages": {"enabled": False, "active": False, "version": None},
        }
    off = runs.processing_off
    return {
        "enabled": off is None,
        "reason": off.code if off else None,
        "message": off.message if off else None,
        "immich_configured": off is None and runs.immich_configured(),
        "free_space": runs.free_space(),
        "messages": runs.messages_status(),
    }


@router.get("/exports")
def list_exports(
    manager: ManagerWithExports, refresh: bool = False, wait: bool = True
) -> Dict[str, Any]:
    """List the exports with what can be done with them, and what was done.

    albums can receive files if the run uploads. Some may get none. messages is null if
    the site can't read any. refresh looks into all exports again. Without wait, this
    returns what is known now: checking says whether to ask again, and is_checking in an
    export that nothing is known of it yet.
    """
    exports, checking = manager.look_at_exports(refresh, wait)
    return {"exports": exports, "checking": checking}


@router.post("", status_code=201)
def create_run(body: StartRunRequest, manager: ManagerWithExports) -> Dict[str, Any]:
    """Add a run to the queue."""
    return manager.create(
        body.exports, body.upload, body.process, body.messages, body.replace_messages
    )


@router.get("")
def list_runs(
    manager: Manager,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before: Annotated[Union[str, None], Query(pattern=r"^run_[0-9a-f]{12}$")] = None,
) -> Dict[str, Any]:
    """List runs, newest first."""
    return {"runs": manager.recent(limit, before)}


@router.get("/{run_id}")
def get_run(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Return a run with its progress."""
    return manager.get(run_id)


@router.post("/{run_id}/cancel")
def cancel_run(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Cancel a run. Its output so far is kept."""
    return manager.cancel(run_id)


@router.post("/{run_id}/upload-again", status_code=201)
def upload_again(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Add a run that uploads the output of this one again, without processing."""
    return manager.upload_again(run_id)


@router.post("/{run_id}/check", status_code=201)
def start_check(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Check whether the output of a run is in Immich. Changes nothing there."""
    return manager.start_check(run_id)


@router.post("/{run_id}/check/cancel")
def cancel_check(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Cancel the check of the output of a run."""
    return manager.cancel_check(run_id)


@router.post("/{run_id}/copies", status_code=201)
def find_copies(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Look for extra copies of the output of a run in Immich. Changes nothing there."""
    return manager.clean_up_copies(run_id)


@router.post("/{run_id}/copies/move", status_code=201)
def move_copies(
    run_id: RunId, body: MoveCopiesRequest, manager: Manager
) -> Dict[str, Any]:
    """Move the copies that were found to the trash of Immich.

    Nothing is moved if there is another number of them by now.
    """
    return manager.clean_up_copies(run_id, body.expected)


@router.post("/{run_id}/copies/cancel")
def cancel_copies(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Stop looking for copies or moving them. Those that were moved stay moved."""
    return manager.cancel_check(run_id, states.COPIES)


@router.get("/{run_id}/events")
def get_events(
    run_id: RunId,
    manager: Manager,
    since: Annotated[int, Query(ge=0, le=2**62)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> Dict[str, Any]:
    """Return the events after a position. Continue with the position in "next"."""
    page = manager.events(run_id, since, limit)
    return {"events": page.events, "next": page.next, "finished": page.finished}


@router.get("/{run_id}/problems")
def get_problems(run_id: RunId, manager: Manager) -> Dict[str, Any]:
    """Return how many problems there were for each reason."""
    problems = manager.problems(run_id)
    return {"total": sum(p["count"] for p in problems), "problems": problems}


@router.get("/{run_id}/problems/files")
def get_problem_files(
    run_id: RunId, reason: str, manager: Manager, limit: Limit = 200, offset: Offset = 0
) -> Dict[str, Any]:
    """Return the names of the files with a problem. unnamed files have none."""
    names, unnamed = manager.problem_files(run_id, reason)
    return {**_page(names, limit, offset), "unnamed": unnamed}


@router.get("/{run_id}/check/files")
def get_check_files(
    run_id: RunId,
    kind: Literal["missing", "unreadable", "not_in_album"],
    manager: Manager,
    limit: Limit = 200,
    offset: Offset = 0,
) -> Dict[str, Any]:
    """Return the names of files from the last check that found something out."""
    return _page(manager.check_files(run_id, kind), limit, offset)


def _page(names: List[str], limit: int, offset: int) -> Dict[str, Any]:
    # Names that aren't Unicode can't be sent as they are
    shown = [
        name.encode("utf-8", "replace").decode() for name in names[offset : offset + limit]
    ]
    return {"total": len(names), "files": shown}


@router.get("/{run_id}/log")
def get_log(run_id: RunId, manager: Manager) -> StreamingResponse:
    """Download the log of a run. It has names of files, but not the text of messages."""
    return StreamingResponse(
        manager.log(run_id),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{run_id}.log"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{run_id}/overlays")
def get_overlay_cases(run_id: RunOrOlder, manager: Manager) -> Dict[str, Any]:
    """Return the Snapchat videos whose overlay isn't clear, with their messages.

    run_id can be "older" here, for the output of the command line.
    """
    return {"cases": manager.overlay_cases(run_id)}


@router.get("/{run_id}/overlays/{case_id}/videos/{number}")
def get_overlay_video(
    run_id: RunOrOlder, case_id: CaseId, number: Position, manager: Manager
) -> FileResponse:
    """Return a video of a case, as it is in the export."""
    return FileResponse(manager.overlay_video(run_id, case_id, number))


@router.get("/{run_id}/overlays/{case_id}/overlays/{number}")
def get_overlay_picture(
    run_id: RunOrOlder,
    case_id: CaseId,
    number: Position,
    manager: Manager,
    cropped: bool = False,
) -> Response:
    """Return an overlay of a case as a PNG. cropped leaves out what is transparent."""
    picture = manager.overlay_picture(run_id, case_id, number, cropped)
    return Response(
        picture,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=600"},
    )


@router.post("/{run_id}/overlays/{case_id}")
def match_overlays(
    run_id: RunOrOlder, case_id: CaseId, body: MatchOverlaysRequest, manager: Manager
) -> Dict[str, Any]:
    """Add the chosen overlays to the videos. Answers when they are written.

    upload is the ID of the run that uploads them, or null if they aren't uploaded.
    """
    upload = manager.match_overlays(run_id, case_id, body.overlays)
    return {"saved": True, "upload": upload}
