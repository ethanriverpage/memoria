"""Endpoints for the connection to Immich and how to upload."""

from typing import Annotated, Any, Dict, Optional, Union

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictInt

from viewer.immich import (
    MAX_CONCURRENCY,
    ImmichError,
    ImmichSettings,
    SetInEnvironment,
)
from viewer.runs.manager import RunError, RunsOff

router = APIRouter(prefix="/api/immich")

NOT_STARTED = RunsOff(
    "NOT_AVAILABLE",
    "This is only available if the site is started with memoria serve.",
)


def _state(request: Request) -> Union[ImmichSettings, RunsOff]:
    settings = getattr(request.app.state, "immich", None)
    if settings is None:
        return NOT_STARTED
    return settings.off or settings


def _settings(state: Annotated[Any, Depends(_state)]) -> ImmichSettings:
    if isinstance(state, RunsOff):
        raise RunError(503, state.code, state.message)
    return state


Settings = Annotated[ImmichSettings, Depends(_settings)]


class ConnectRequest(BaseModel):
    """Where Immich is, and an API key. The address can come from the environment."""

    key: SecretStr
    url: Optional[str] = None


class UpdateRequest(BaseModel):
    """How to upload. What is left out stays the same."""

    model_config = ConfigDict(extra="forbid")

    concurrency: Optional[Annotated[StrictInt, Field(ge=1, le=MAX_CONCURRENCY)]] = None
    tag_platforms: Optional[StrictBool] = None


@router.get("")
def status(state: Annotated[Any, Depends(_state)]) -> Dict[str, Any]:
    """Return the settings in use. Never includes the key.

    from_environment lists those that can't be changed here: url, key, concurrency and
    tag_platforms.
    """
    if isinstance(state, RunsOff):
        return {"enabled": False, "message": state.message}
    return {"enabled": True, "message": None, **state.describe()}


@router.put("")
def connect(body: ConnectRequest, settings: Settings) -> Dict[str, Any]:
    """Save the address and key, if Immich accepts them and the key may do enough."""
    try:
        settings.connect(body.url, body.key.get_secret_value())
    except ValueError as e:
        raise RunError(400, "IMMICH_INVALID", str(e)) from None
    except ImmichError as e:
        raise RunError(502, "IMMICH_UNAVAILABLE", str(e)) from None
    except SetInEnvironment:
        raise _set_in_environment() from None
    return status(settings)


@router.patch("")
def update(body: UpdateRequest, settings: Settings) -> Dict[str, Any]:
    """Change how to upload. Runs that have started keep what they had."""
    try:
        settings.update(body.concurrency, body.tag_platforms)
    except SetInEnvironment:
        raise _set_in_environment() from None
    return status(settings)


@router.delete("")
def disconnect(settings: Settings) -> Dict[str, Any]:
    """Forget the address and key that were saved here."""
    settings.disconnect()
    return status(settings)


def _set_in_environment() -> RunError:
    return RunError(
        409, "SET_IN_ENVIRONMENT", "This is set in the environment. Change it there."
    )
