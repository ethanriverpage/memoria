"""
FastAPI server for Messages Archive Web App.

Provides REST API endpoints for the multi-platform message archive system.
"""

import logging
import os
import sys
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from viewer.api.dependencies import get_database_path

# Import routes
from viewer.api.routes import health
from viewer.api.routes import conversations
from viewer.api.routes import messages
from viewer.api.routes import contacts
from viewer.api.routes import import_
from viewer.api.routes import search
from viewer.api.routes import media
from viewer.api.routes import gallery
from viewer.api.routes import settings
from viewer.api.routes import stats
from viewer.api.routes import weaver
from viewer.api.routes import runs
from viewer.api.routes import issues
from viewer.api.routes import captions
from viewer.api.routes import immich

# Initialize database connection
from viewer.db import init_database, init_pool, close_pool
from viewer.locks import SITE_LOCK, Locked, database_job, file_lock
from viewer.pipeline.history import ImportHistoryManager
from viewer.runs.manager import DataFolderInUse, RunError, RunManager


def initialize_app():
    """Initialize the application on startup."""
    # Get database path from environment or use default
    db_path = get_database_path()

    # Initialize database
    print(f"Initializing database at: {db_path}")
    init_database(db_path)
    print("Database initialized successfully")

    # Initialize connection pool
    pool_size = int(os.getenv("DB_POOL_SIZE", "10"))
    init_pool(max_size=pool_size)
    print(f"Connection pool initialized (max_size={pool_size})")

    try:
        with database_job(db_path, "start"):
            interrupted = ImportHistoryManager().mark_interrupted()
    except Locked:
        interrupted = 0  # An import went on while the site was off
    if interrupted:
        print(f"Marked {interrupted} interrupted import(s) as failed")


@contextmanager
def _hold_data_folder() -> Iterator[None]:
    """Keep commands away that need the database for themselves."""
    database: Path = get_database_path()
    if str(database) == ":memory:":
        yield
        return
    database.parent.mkdir(parents=True, exist_ok=True)
    try:
        with file_lock(database.parent / SITE_LOCK, shared=True):
            yield
    except Locked:
        if sys.platform != "win32":
            raise RuntimeError(
                "memoria update-paths is working on this data folder. Wait for it."
            ) from None
        yield  # Windows can't share the lock with another site


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Lifespan context manager for startup/shutdown events.

    _app is the whole site under memoria serve, so app below is the one meant.
    """
    with _hold_data_folder():
        async with _run_app():
            yield


@asynccontextmanager
async def _run_app():
    initialize_app()
    manager = getattr(app.state, "runs", None)
    if isinstance(manager, RunManager):
        try:
            manager.start()
        except DataFolderInUse:
            app.state.runs = runs.RunsOff(
                "DATA_IN_USE",
                "Another memoria serve uses the same data folder. Stop it, then "
                "restart this one.",
            )
            manager = None
    yield
    if isinstance(manager, RunManager):
        manager.stop()  # The current run goes on
    # Cleanup on shutdown
    close_pool()
    print("Connection pool closed")


logger = logging.getLogger(__name__)

# Create FastAPI app
app = FastAPI(
    title="Messages Archive API",
    description="API for multi-platform message archive system",
    version="2.0.0",
    lifespan=lifespan,
)

# Configure CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


# Global exception handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Global exception handler for unhandled errors."""
    logger.exception("Unhandled error in %s", request.url.path, exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": str(exc),
                "details": {},
            }
        },
    )


app.add_exception_handler(RunError, runs.handle_run_error)


# Include routers
app.include_router(health.router, tags=["health"])
app.include_router(conversations.router, tags=["conversations"])
app.include_router(messages.router, tags=["messages"])
app.include_router(contacts.router, tags=["contacts"])
app.include_router(import_.router, tags=["import"])
app.include_router(search.router, tags=["search"])
app.include_router(media.router, tags=["media"])
app.include_router(gallery.router, tags=["gallery"])
app.include_router(settings.router, tags=["settings"])
app.include_router(stats.router, tags=["stats"])
app.include_router(weaver.router, tags=["weaver"])
app.include_router(runs.router, tags=["runs"])
app.include_router(issues.router, tags=["issues"])
app.include_router(captions.router, tags=["captions"])
app.include_router(immich.router, tags=["immich"])


if __name__ == "__main__":
    import uvicorn

    # Get port from environment or default to 8000
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "127.0.0.1")

    uvicorn.run(app, host=host, port=port)
