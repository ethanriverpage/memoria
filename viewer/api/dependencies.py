"""Shared FastAPI dependencies for the backend API."""

from functools import lru_cache
from pathlib import Path
import os

from viewer.contacts.service import ContactService, get_contact_service
from viewer.pipeline.coordinator import ImportCoordinator
from viewer.pipeline.history import ImportHistoryManager

# Import processors package to trigger registration
import viewer.processors  # noqa: F401


@lru_cache
def get_contact_service_dep() -> ContactService:
    """Get contact service singleton for dependency injection."""
    return get_contact_service()


@lru_cache
def get_import_coordinator() -> ImportCoordinator:
    """Get import coordinator singleton."""
    # Determine paths based on environment
    project_root = _get_project_root()
    import_root = Path(os.getenv("IMPORT_ROOT", project_root / "import"))
    
    return ImportCoordinator(import_root=import_root)


@lru_cache
def get_import_history() -> ImportHistoryManager:
    """Get import history manager singleton."""
    return ImportHistoryManager()


def _get_project_root() -> Path:
    """Get project root directory from environment or default."""
    project_root_env = os.getenv("PROJECT_ROOT")
    if project_root_env:
        return Path(project_root_env)
    # Local fallback: viewer/api/dependencies.py -> project root
    return Path(__file__).resolve().parent.parent.parent


def get_database_path() -> Path:
    """Get the database file path."""
    project_root = _get_project_root()
    return Path(os.getenv("DATABASE_PATH", project_root / "data" / "messages.db"))

