"""Import endpoints for managing the import pipeline."""

import logging
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, List
from datetime import datetime
from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel

from viewer.db import exclusive_database_access, get_connection, get_db_path, init_database
from viewer.db.enums import MEDIA_PLATFORMS, ImportStatus
from viewer.pipeline.coordinator import ImportCoordinator
from viewer.pipeline.history import ImportHistoryManager
from viewer.locks import Locked, database_job
from viewer.playable import delete_playable
from viewer.processors.registry import get_registry
from viewer.processors.snapchat import unpacked_exports_folder

from viewer.runs.import_step import JOB as IMPORT_JOB
from viewer.runs.manager import RunManager

from viewer.api.dependencies import get_import_coordinator, get_import_history
from .runs import NOT_STARTED

router = APIRouter()

logger = logging.getLogger(__name__)


@contextmanager
def exclusive_job(job: str) -> Iterator[None]:
    """
    Reserve the database for a job during a request.
    
    Refuses with 409 if another one runs, also in the process of a run.
    """
    try:
        lock = database_job(Path(get_db_path()), job)
        lock.__enter__()
    except Locked as e:
        raise _conflict(e.job == IMPORT_JOB) from None
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _conflict(is_import: bool) -> HTTPException:
    return _error(
        409,
        "IMPORT_IN_PROGRESS",
        "Messages are being added right now. Wait until that is done."
        if is_import
        else "Another operation on the database is still running",
    )


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message, "details": {}}},
    )


def _manager(request: Request) -> RunManager:
    """Return what runs imports, or refuse if there is nothing."""
    runs = getattr(request.app.state, "runs", None)
    if isinstance(runs, RunManager):
        return runs
    off = runs or NOT_STARTED
    raise _error(503, off.code, off.message)


# =============================================================================
# RESPONSE MODELS
# =============================================================================

class ExportInfo(BaseModel):
    """Information about a detected export."""
    platform: str
    path: str
    estimated_messages: int
    status: Optional[str] = None


class StartImportRequest(BaseModel):
    """Request to start import."""
    dry_run: bool = False
    full_reimport: bool = False
    export_paths: Optional[List[str]] = None  # If specified, only import these exports


class ImportWarning(BaseModel):
    """Warning from import scan."""
    type: str
    platform: Optional[str] = None
    message: str


class ImportStartResponse(BaseModel):
    """Response when starting import."""
    import_id: Optional[str] = None
    status: str
    started_at: Optional[datetime] = None
    
    # For dry run
    exports_found: List[ExportInfo] = []
    estimated_total_messages: int = 0
    estimated_new_contacts: int = 0
    warnings: List[ImportWarning] = []


class ImportProgress(BaseModel):
    """Import progress details."""
    current: int
    total: int
    percent: int


class ImportStatusResponse(BaseModel):
    """Response for import status."""
    import_id: Optional[str] = None
    status: str
    phase: Optional[str] = None
    progress: Optional[ImportProgress] = None
    exports_processing: List[ExportInfo] = []
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None


class ImportHistoryItem(BaseModel):
    """Import history item."""
    import_id: str
    status: str
    started_at: datetime
    completed_at: Optional[datetime] = None
    messages_imported: int = 0
    messages_skipped: int = 0
    contacts_created: int = 0
    contacts_merged: int = 0


class ImportHistoryResponse(BaseModel):
    """Response for import history."""
    items: List[ImportHistoryItem]


class ImportCancelResponse(BaseModel):
    """Response for import cancellation."""
    import_id: str
    status: str
    messages_imported: int
    message: str


class ClearDataResponse(BaseModel):
    """Response for clearing all imported data."""
    success: bool
    messages_deleted: int
    conversations_deleted: int
    attachments_deleted: int
    contacts_deleted: int = 0
    message: str


class VCardImportResponse(BaseModel):
    """Response for vCard import."""
    status: str
    contacts_created: int
    contacts_updated: int
    identities_added: int
    photos_imported: int
    errors: int


class ScanExportsResponse(BaseModel):
    """Response for scanning available exports."""
    exports: List[ExportInfo]
    total_estimated_messages: int
    warnings: List[ImportWarning] = []


# =============================================================================
# ENDPOINTS
# =============================================================================

@router.post("/api/import/clear", response_model=ClearDataResponse)
def clear_data(
    request: Request,
    coordinator: ImportCoordinator = Depends(get_import_coordinator),
):
    """Delete everything: messages, contacts, import history and settings."""
    db_path = Path(get_db_path())
    
    with exclusive_job("clear"):
        try:
            with get_connection() as conn:
                counts = {
                    table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in ("messages", "conversations", "attachments", "contacts")
                }
            
            # Close pooled connections first: they would keep reading the deleted file
            with exclusive_database_access():
                for suffix in ("", "-wal", "-shm"):
                    Path(f"{db_path}{suffix}").unlink(missing_ok=True)
                coordinator.reset_caches()
                init_database(db_path)
            # Only copies: the zips they are from are in the import folder
            shutil.rmtree(unpacked_exports_folder(), ignore_errors=True)
            delete_playable()
            # Kept in a file of its own, with the key
            immich = getattr(request.app.state, "immich", None)
            if immich is not None:
                immich.clear()
        except TimeoutError as e:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": {
                        "code": "DATABASE_BUSY",
                        "message": "The database is busy. Nothing was deleted; try again.",
                        "details": {}
                    }
                }
            ) from e
        except Exception as e:
            logger.exception("Failed to clear data")
            raise HTTPException(
                status_code=500,
                detail=f"Failed to clear data: {str(e)}"
            ) from e
    
    runs = getattr(request.app.state, "runs", None)
    if isinstance(runs, RunManager):
        # The output is still there, for messages that are added again
        runs.link_outputs()
    logger.info("Cleared all data")
    return ClearDataResponse(
        success=True,
        messages_deleted=counts["messages"],
        conversations_deleted=counts["conversations"],
        attachments_deleted=counts["attachments"],
        contacts_deleted=counts["contacts"],
        message="All data cleared (database deleted and reinitialized)"
    )


@router.post("/api/import/vcard", response_model=VCardImportResponse)
def import_vcard(
    coordinator: ImportCoordinator = Depends(get_import_coordinator),
):
    """Import contacts.vcf from the folder with the exports."""
    from viewer.contacts.vcard_importer import VCardImporter
    
    vcf_path = coordinator.import_root / "contacts.vcf"
    
    if not vcf_path.exists():
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "VCARD_NOT_FOUND",
                    "message": f"vCard file not found at {vcf_path}",
                    "details": {"path": str(vcf_path)}
                }
            }
        )
    
    try:
        with exclusive_job("vcard"):
            stats = VCardImporter().import_file(vcf_path)
        
        return VCardImportResponse(
            status="completed",
            contacts_created=stats.get("contacts_created", 0),
            contacts_updated=stats.get("contacts_updated", 0),
            identities_added=stats.get("identities_added", 0),
            photos_imported=stats.get("photos_imported", 0),
            errors=stats.get("errors", 0),
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={
                "error": {
                    "code": "VCARD_IMPORT_FAILED",
                    "message": f"vCard import failed: {str(e)}",
                    "details": {}
                }
            }
        )


@router.get("/api/import/scan", response_model=ScanExportsResponse)
def scan_exports(
    coordinator: ImportCoordinator = Depends(get_import_coordinator),
):
    """Scan import directory for available exports without starting import."""
    
    registry = get_registry()
    exports = registry.scan_import_directory(coordinator.import_root)
    
    export_infos = [
        ExportInfo(
            platform=e.platform.value,
            path=str(e.path),
            estimated_messages=e.estimated_messages,
        )
        for e in exports
    ]
    
    # Check for VCF contacts file
    vcf_path = coordinator.import_root / "contacts.vcf"
    if vcf_path.exists():
        # Count contacts in VCF file (rough estimate by counting BEGIN:VCARD)
        try:
            content = vcf_path.read_text(errors='ignore')
            contact_count = content.count('BEGIN:VCARD')
            export_infos.insert(0, ExportInfo(
                platform="contacts",
                path=str(vcf_path),
                estimated_messages=contact_count,  # Using messages field for contact count
                status="contacts"
            ))
        except Exception:
            # If we can't read the file, still show it but with unknown count
            export_infos.insert(0, ExportInfo(
                platform="contacts",
                path=str(vcf_path),
                estimated_messages=0,
                status="contacts"
            ))
    
    # Gather warnings
    warnings = []
    for e in exports:
        if e.me_identity is None and e.platform not in MEDIA_PLATFORMS:
            warnings.append(ImportWarning(
                type="ambiguous_me",
                platform=e.platform.value,
                message=f"Could not determine account owner for {e.platform.value} export"
            ))
    
    return ScanExportsResponse(
        exports=export_infos,
        total_estimated_messages=sum(e.estimated_messages for e in export_infos if e.platform != "contacts"),
        warnings=warnings,
    )

@router.post("/api/import/start", response_model=ImportStartResponse)
def start_import(
    request: StartImportRequest,
    http_request: Request,
    coordinator: ImportCoordinator = Depends(get_import_coordinator),
):
    """Add a run that imports exports, or perform a dry run."""
    # Dry run - just scan and return stats
    if request.dry_run:
        registry = get_registry()
        exports = registry.scan_import_directory(coordinator.import_root)
        
        export_infos = [
            ExportInfo(
                platform=e.platform.value,
                path=str(e.path),
                estimated_messages=e.estimated_messages,
            )
            for e in exports
        ]
        
        # Gather warnings
        warnings = []
        for e in exports:
            if e.me_identity is None and e.platform not in MEDIA_PLATFORMS:
                warnings.append(ImportWarning(
                    type="ambiguous_me",
                    platform=e.platform.value,
                    message=f"Could not determine account owner for {e.platform.value} export"
                ))
        
        return ImportStartResponse(
            import_id=None,
            status="dry_run_complete",
            exports_found=export_infos,
            estimated_total_messages=sum(e.estimated_messages for e in export_infos),
            estimated_new_contacts=0,  # We can't easily estimate this
            warnings=warnings,
        )
    
    with exclusive_job("start"):
        manager = _manager(http_request)
        if manager.importing():
            raise _conflict(is_import=True)
        run = manager.create(
            manager.names_of(request.export_paths),
            process=False,
            messages=True,
            replace_messages=request.full_reimport,
        )
    return ImportStartResponse(
        import_id=run["id"], status="running", started_at=run["created_at"]
    )


@router.get("/api/import/status", response_model=ImportStatusResponse)
def get_import_status(
    request: Request,
    history: ImportHistoryManager = Depends(get_import_history),
):
    """Get current import status."""
    manager = getattr(request.app.state, "runs", None)
    run = manager.importing() if isinstance(manager, RunManager) else None
    if run:
        current = run["messages"]["current"] or {}
        done, total = current.get("done") or 0, current.get("total") or 0
        return ImportStatusResponse(
            import_id=run["id"],
            status="running",
            phase=current.get("phase") or "waiting",
            progress=ImportProgress(
                current=done, total=total, percent=min(100, 100 * done // total)
            )
            if total
            else None,
            exports_processing=[
                ExportInfo(
                    platform=current.get("platform") or "unknown",
                    path=name,
                    estimated_messages=total,
                    status="processing",
                )
                for name in run["exports"]
            ],
            started_at=run["messages"]["started_at"] or run["created_at"],
        )
    
    # No running import - check for recent completed import
    recent = history.get_history(limit=1)
    if recent:
        log = recent[0]
        return ImportStatusResponse(
            import_id=log.id,
            status=log.status.value,
            phase="complete" if log.status == ImportStatus.COMPLETED else "idle",
            progress=None,
            exports_processing=[],
            started_at=log.started_at,
            completed_at=log.completed_at,
            error=log.error_message,
        )
    
    # No imports at all
    return ImportStatusResponse(
        import_id=None,
        status="idle",
        phase="idle",
        progress=None,
        exports_processing=[],
        started_at=None,
        completed_at=None,
        error=None,
    )


@router.get("/api/import/history", response_model=ImportHistoryResponse)
def get_import_history_endpoint(
    history: ImportHistoryManager = Depends(get_import_history),
):
    """Get import history."""
    
    logs = history.get_history(limit=20)
    
    return ImportHistoryResponse(
        items=[
            ImportHistoryItem(
                import_id=log.id,
                status=log.status.value,
                started_at=log.started_at,
                completed_at=log.completed_at,
                messages_imported=log.messages_added,
                messages_skipped=log.messages_skipped,
                contacts_created=log.contacts_created,
                contacts_merged=log.contacts_merged,
            )
            for log in logs
        ]
    )


@router.post("/api/import/cancel", response_model=ImportCancelResponse)
def cancel_import(request: Request):
    """Cancel the run that imports."""
    manager = getattr(request.app.state, "runs", None)
    run = manager.importing() if isinstance(manager, RunManager) else None
    if run is None:
        raise _error(400, "NO_IMPORT_RUNNING", "No import is currently running")
    manager.cancel(run["id"])
    current = run["messages"]["current"] or {}
    return ImportCancelResponse(
        import_id=run["id"],
        status="cancelled",
        messages_imported=current.get("added") or 0,
        message="Import cancelled by user",
    )
