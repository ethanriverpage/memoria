"""Endpoints for starting runs of memoria and following them."""

from dataclasses import dataclass
from typing import Annotated, Any, Dict, List, Union

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from viewer.runs.manager import RunError, RunManager

router = APIRouter(prefix="/api/runs")


@dataclass(frozen=True)
class RunsOff:
    """Why runs can't be used on this site."""

    code: str
    message: str


NOT_STARTED = RunsOff(
    "NOT_AVAILABLE", "Runs are only available if the site is started with memoria serve."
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
    if not runs.exports.is_available():
        raise RunError(
            503,
            "EXPORTS_MISSING",
            "The exports folder can't be found. Check that its drive is connected.",
        )
    return runs


Manager = Annotated[RunManager, Depends(_manager)]
ManagerWithExports = Annotated[RunManager, Depends(_manager_with_exports)]
RunId = Annotated[str, Path(pattern=r"^run_[0-9a-f]{12}$")]


class StartRunRequest(BaseModel):
    """Names of exports, never paths."""

    model_config = ConfigDict(extra="forbid")

    exports: List[Annotated[StrictStr, Field(max_length=255)]] = Field(max_length=1000)
    upload: StrictBool = False


@router.get("/status")
def status(runs: Annotated[Any, Depends(_runs)]) -> Dict[str, Any]:
    """Say whether runs can be used, and why not. free_space is in bytes."""
    if isinstance(runs, RunsOff):
        return {
            "enabled": False,
            "reason": runs.code,
            "message": runs.message,
            "immich_configured": False,
            "free_space": None,
        }
    return {
        "enabled": True,
        "reason": None,
        "message": None,
        "immich_configured": runs.immich_configured(),
        "free_space": runs.free_space(),
    }


@router.get("/exports")
def list_exports(manager: ManagerWithExports) -> Dict[str, Any]:
    """List the exports with the processors that recognize them.

    albums can receive files if the run uploads. Some may get none.
    """
    last = manager.last_runs()
    return {
        "exports": [
            {
                "name": name,
                "processors": manager.exports.processors(name),
                "albums": manager.exports.albums(name),
                "last_run": last.get(name),
            }
            for name in manager.exports.names()
        ]
    }


@router.post("", status_code=201)
def create_run(body: StartRunRequest, manager: ManagerWithExports) -> Dict[str, Any]:
    """Add a run to the queue."""
    return manager.create(body.exports, body.upload)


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
