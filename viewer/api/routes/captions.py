"""Endpoints for writing the names of contacts into the captions in Immich."""

from typing import Annotated, Any, Dict, Literal, Union

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, StrictBool

from viewer.api.routes.runs import RunsOff
from viewer.captions.jobs import CaptionJobs
from viewer.pipeline.history import ImportHistoryManager
from viewer.runs.manager import RunError

router = APIRouter(prefix="/api/captions")

NOT_STARTED = RunsOff(
    "NOT_AVAILABLE",
    "This is only available if the site is started with memoria serve.",
)


def _captions(request: Request) -> Union[CaptionJobs, RunsOff]:
    return getattr(request.app.state, "captions", NOT_STARTED)


def _jobs(captions: Annotated[Any, Depends(_captions)]) -> CaptionJobs:
    if isinstance(captions, RunsOff):
        raise RunError(503, captions.code, captions.message)
    return captions


Jobs = Annotated[CaptionJobs, Depends(_jobs)]


class StartRequest(BaseModel):
    """What to do. match_names doesn't matter for undo."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["preview", "apply", "undo"]
    match_names: StrictBool = False


@router.get("")
def status(captions: Annotated[Any, Depends(_captions)]) -> Dict[str, Any]:
    """Say whether this can be used, and how the current or last job is doing.

    renamed is the number of captions that can be put back.
    """
    if isinstance(captions, RunsOff):
        return {
            "enabled": False,
            "message": captions.message,
            "immich_configured": False,
            "renamed": 0,
            "job": None,
        }
    return {
        "enabled": True,
        "message": None,
        "immich_configured": captions.immich_configured(),
        "renamed": captions.renamed(),
        "job": captions.current(),
    }


@router.post("", status_code=201)
def start(body: StartRequest, jobs: Jobs) -> Dict[str, Any]:
    """Start a preview, write the names, or put the original captions back."""
    if body.action != "undo" and ImportHistoryManager().get_current():
        raise RunError(
            409,
            "IMPORT_RUNNING",
            "An import is changing your contacts. Try again when it is done.",
        )
    return {"job": jobs.start(body.action, body.match_names)}


@router.post("/cancel")
def cancel(jobs: Jobs) -> Dict[str, Any]:
    """Stop the current job. Captions that were changed already stay."""
    return {"job": jobs.cancel()}


@router.get("/names")
def names(jobs: Jobs) -> Dict[str, Any]:
    """Return who gets a name and who was left alone, from the last finished job.

    Each of the renames has a number of captions, and one of them as an example.
    """
    return jobs.names()
