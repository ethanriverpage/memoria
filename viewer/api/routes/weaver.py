"""Endpoints for contacts from Weaver."""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, SecretStr

from viewer.contacts.weaver import (
    WeaverClient,
    WeaverConnection,
    WeaverConnectionStore,
    WeaverError,
    import_vcards,
    normalize_url,
)

from .import_ import exclusive_job

router = APIRouter()


# =============================================================================
# REQUEST AND RESPONSE MODELS
# =============================================================================

class WeaverConnectRequest(BaseModel):
    """Where Weaver is, and an API token with the read scope."""
    url: str
    token: SecretStr


class WeaverStatusResponse(BaseModel):
    """The connection to Weaver. Never includes the token."""
    connected: bool
    url: Optional[str] = None
    last_synced_at: Optional[str] = None


class WeaverSyncResponse(BaseModel):
    """What an update from Weaver changed."""
    contacts_created: int
    contacts_updated: int
    identities_added: int
    photos_imported: int
    contacts_merged: int
    matches_suggested: int
    skipped_no_identifiers: int
    errors: int


# =============================================================================
# ENDPOINTS
# =============================================================================

@router.get("/api/weaver", response_model=WeaverStatusResponse)
def get_weaver_status():
    """Get the connection to Weaver."""
    connection = WeaverConnectionStore().load()
    if connection is None:
        return WeaverStatusResponse(connected=False)
    return WeaverStatusResponse(
        connected=True, url=connection.url, last_synced_at=connection.last_synced_at
    )


@router.put("/api/weaver", response_model=WeaverStatusResponse)
def connect_weaver(request: WeaverConnectRequest):
    """
    Connect to Weaver, if it can be read with the token.

    Always takes both, so that nobody can have a saved token sent to another address.
    """
    token = request.token.get_secret_value().strip()
    if not token:
        raise _error(400, "WEAVER_INVALID", "Enter a token.")
    try:
        connection = WeaverConnection(normalize_url(request.url), token)
    except ValueError as e:
        raise _error(400, "WEAVER_INVALID", str(e)) from e
    try:
        WeaverClient(connection).check()
    except WeaverError as e:
        raise _error(502, "WEAVER_UNAVAILABLE", str(e)) from e

    WeaverConnectionStore().save(connection)
    return get_weaver_status()


@router.delete("/api/weaver", response_model=WeaverStatusResponse)
def disconnect_weaver():
    """Forget the address and token. Contacts stay."""
    WeaverConnectionStore().delete()
    return get_weaver_status()


@router.post("/api/weaver/sync", response_model=WeaverSyncResponse)
def sync_from_weaver():
    """Update contacts from Weaver. Names and photos set by the user are kept."""
    store = WeaverConnectionStore()
    connection = store.load()
    if connection is None:
        raise _error(400, "WEAVER_NOT_CONNECTED", "Connect Weaver in Settings first.")
    try:
        content = WeaverClient(connection).export_vcards()
    except WeaverError as e:
        raise _error(502, "WEAVER_UNAVAILABLE", str(e)) from e

    with exclusive_job("weaver"):
        result = WeaverSyncResponse(**import_vcards(content))
        # Not if it was disconnected or changed in the meantime
        if store.load() == connection:
            store.mark_synced(connection)
    return result


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message, "details": {}}},
    )
