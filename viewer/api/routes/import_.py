"""Import endpoints for managing the import pipeline."""

import logging
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, List
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends
from pydantic import BaseModel
import threading

from viewer.db import exclusive_database_access, get_connection, get_db_path, init_database
from viewer.db.enums import ImportStatus
from viewer.pipeline.coordinator import ImportCoordinator
from viewer.pipeline.history import ImportHistoryManager
from viewer.processors.registry import get_registry
from viewer.processors.snapchat import unpacked_exports_folder

from viewer.api.dependencies import get_import_coordinator, get_import_history

router = APIRouter()

logger = logging.getLogger(__name__)

# Jobs that change the whole database run one at a time
_current_import_id: Optional[str] = None
_current_job: Optional[str] = None
_import_lock = threading.Lock()


def _claim_job(job: str) -> None:
    """Reserve the database for a job, or refuse with 409 if another one runs."""
    global _current_job
    with _import_lock:
        if _current_job is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "IMPORT_IN_PROGRESS",
                        "message": (
                            "An import is already running"
                            if _current_job == "import"
                            else "Another operation on the database is still running"
                        ),
                        "details": {}
                    }
                }
            )
        _current_job = job


def _release_job() -> None:
    global _current_job, _current_import_id
    with _import_lock:
        _current_job = None
        _current_import_id = None


@contextmanager
def exclusive_job(job: str) -> Iterator[None]:
    """Hold the database for the duration of a request."""
    _claim_job(job)
    try:
        yield
    finally:
        _release_job()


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
    """Import contacts from vCard file (./import/contacts.vcf)."""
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
        if e.me_identity is None:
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
    background_tasks: BackgroundTasks,
    coordinator: ImportCoordinator = Depends(get_import_coordinator),
    history: ImportHistoryManager = Depends(get_import_history),
):
    """Start an import operation or perform a dry run."""
    global _current_import_id
    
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
            if e.me_identity is None:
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
    
    # Start real import in background
    _claim_job("import")
    try:
        import_log = history.create_log()
    except Exception:
        _release_job()
        raise
    _current_import_id = import_log.id
    
    background_tasks.add_task(
        _run_import_background,
        coordinator,
        history,
        import_log.id,
        request.full_reimport,
        request.export_paths,
    )
    
    return ImportStartResponse(
        import_id=import_log.id,
        status="running",
        started_at=import_log.started_at,
    )


@router.get("/api/import/status", response_model=ImportStatusResponse)
def get_import_status(
    coordinator: ImportCoordinator = Depends(get_import_coordinator),
    history: ImportHistoryManager = Depends(get_import_history),
):
    """Get current import status."""
    # Read once: the import can finish during this request
    import_id = _current_import_id
    if import_id:
        log = history.get_log(import_id)
        if log:
            progress_data = coordinator.get_status()
            
            progress = None
            if progress_data.messages_total > 0:
                progress = ImportProgress(
                    current=progress_data.messages_processed,
                    total=progress_data.messages_total,
                    percent=progress_data.percent,
                )
            
            # Build export info from current export if available
            exports_processing = []
            if progress_data.current_export:
                # Extract platform from path (e.g., /app/import/imessage/... -> imessage)
                path_parts = progress_data.current_export.split("/")
                platform = "unknown"
                for i, part in enumerate(path_parts):
                    if part == "import" and i + 1 < len(path_parts):
                        platform = path_parts[i + 1]
                        break
                
                exports_processing.append(ExportInfo(
                    platform=progress_data.current_platform or "unknown",
                    path=progress_data.current_export,
                    estimated_messages=progress_data.messages_total,
                    status="processing",
                ))
            
            return ImportStatusResponse(
                import_id=log.id,
                status=log.status.value,
                phase=progress_data.phase,
                progress=progress,
                exports_processing=exports_processing,
                started_at=log.started_at,
                completed_at=log.completed_at,
                error=log.error_message,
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
def cancel_import(
    coordinator: ImportCoordinator = Depends(get_import_coordinator),
):
    """Cancel running import."""
    import_id = _current_import_id
    if not import_id:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "NO_IMPORT_RUNNING",
                    "message": "No import is currently running",
                    "details": {}
                }
            }
        )
    
    # Request cancellation
    cancelled = coordinator.cancel()
    
    if not cancelled:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "NO_IMPORT_RUNNING",
                    "message": "No import is currently running",
                    "details": {}
                }
            }
        )
    
    return ImportCancelResponse(
        import_id=import_id,
        status="cancelled",
        messages_imported=coordinator.get_status().messages_added,
        message="Import cancelled by user",
    )


# =============================================================================
# BACKGROUND TASK
# =============================================================================

def _run_import_background(
    coordinator: ImportCoordinator,
    history: ImportHistoryManager,
    import_id: str,
    full_reimport: bool,
    export_paths: Optional[List[str]] = None,
):
    """Run import in background thread."""
    try:
        # Run the import
        import_log = coordinator.run(
            dry_run=False,
            full_reimport=full_reimport,
            export_paths=export_paths,
            import_id=import_id,
        )
        
        # The coordinator returns the log with final status
        history.update_log(import_log)
        
    except Exception as e:
        logger.exception("Import failed")
        log = history.get_log(import_id)
        if log:
            log.status = ImportStatus.FAILED
            log.error_message = str(e)
            log.completed_at = datetime.now(timezone.utc)
            history.update_log(log)
    
    finally:
        _release_job()

