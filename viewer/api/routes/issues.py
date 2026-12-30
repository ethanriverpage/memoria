"""Endpoints for what runs couldn't process. They take IDs, and never paths."""

from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from viewer.api.routes.media import guess_mime_type, make_thumbnail, serve_file
from viewer.api.routes.runs import Limit, Manager, Offset
from viewer.runs.issues import Filter

router = APIRouter(prefix="/api/issues")

Kind = Literal["unmatched_media", "not_accounted", "failed_file", "missing_media"]
IssueId = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]
Text = Annotated[str, Field(max_length=255)]


def _filter(
    kind: Optional[Kind] = None,
    reason: Annotated[Optional[str], Query(max_length=255)] = None,
    platform: Annotated[Optional[List[str]], Query(max_length=1000)] = None,
    export: Annotated[Optional[List[str]], Query(max_length=1000)] = None,
    run: Annotated[Optional[str], Query(pattern=r"^run_[0-9a-f]{12}$")] = None,
    reviewed: Optional[bool] = None,
) -> Filter:
    return Filter(kind, reason, platform, export, run, reviewed)


Wanted = Annotated[Filter, Depends(_filter)]


class ReviewRequest(BaseModel):
    """Which issues to mark: some of them, or all that match."""

    model_config = ConfigDict(extra="forbid")

    reviewed: StrictBool
    ids: Optional[List[Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{16}$")]]] = Field(
        None, max_length=100_000
    )
    kind: Optional[Kind] = None
    reason: Optional[Text] = None
    platform: List[Text] = Field([], max_length=1000)
    export: List[Text] = Field([], max_length=1000)
    run: Optional[Annotated[str, Field(pattern=r"^run_[0-9a-f]{12}$")]] = None


@router.get("")
def get_issues(wanted: Wanted, manager: Manager) -> Dict[str, Any]:
    """Count issues by kind and reason.

    left is the number of all issues that aren't reviewed. unchecked are exports that
    were processed without checking that all of their files are accounted for.
    """
    return manager.issues(wanted)


@router.get("/overlays")
def get_unclear_overlays(manager: Manager) -> Dict[str, Any]:
    """Count the Snapchat messages whose overlay isn't clear, for each run."""
    return {"runs": manager.unclear_overlays()}


@router.get("/files")
def get_issue_files(
    wanted: Wanted, manager: Manager, limit: Limit = 200, offset: Offset = 0
) -> Dict[str, Any]:
    """Return a page of the files with an issue."""
    return manager.issue_files(wanted, limit, offset)


@router.get("/files/{issue_id}")
def get_issue_file(
    issue_id: IssueId, manager: Manager, original: bool = False
) -> Response:
    """Return the file of an issue, in a format that browsers know if possible.

    original returns it as it is.
    """
    path, name = manager.issue_file(issue_id)
    if original:
        return FileResponse(path, media_type="application/octet-stream", filename=name)
    mime_type = guess_mime_type(path)
    # Its name is all that is known about it, so a page must not run in the site
    if not mime_type.startswith(("image/", "video/", "audio/")) or "svg" in mime_type:
        mime_type = "application/octet-stream"
    response = serve_file(path, mime_type, name)
    return response or FileResponse(path, media_type=mime_type, filename=name)


@router.get("/files/{issue_id}/thumbnail")
def get_issue_thumbnail(issue_id: IssueId, manager: Manager) -> Response:
    """Return a small picture of a photo or video."""
    path, _ = manager.issue_file(issue_id)
    thumbnail = make_thumbnail(path, guess_mime_type(path))
    if not thumbnail:
        error = {"code": "NO_THUMBNAIL", "message": "There is no thumbnail."}
        raise HTTPException(404, {"error": {**error, "details": {}}})
    return Response(
        thumbnail,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.post("/reviewed")
def review_issues(body: ReviewRequest, manager: Manager) -> Dict[str, Any]:
    """Mark issues as reviewed, or undo that. No file is changed.

    ids are those that changed. Send them to undo it.
    """
    wanted = Filter(body.kind, body.reason, body.platform, body.export, body.run)
    return {"ids": manager.review_issues(wanted, body.ids, body.reviewed)}
