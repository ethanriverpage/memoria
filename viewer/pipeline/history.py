"""Import history tracking."""

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from viewer.db import get_connection, get_transaction, ImportLog
from viewer.db.enums import ImportStatus

logger = logging.getLogger(__name__)


class ImportHistoryManager:
    """
    Manages import history records.
    
    Tracks:
    - When imports were run
    - What exports were processed
    - Statistics (messages added/skipped/failed)
    - Errors if any
    """
    
    def create_log(self) -> ImportLog:
        """
        Create a new import log entry.
        
        Returns:
            New ImportLog with generated ID
        """
        log = ImportLog(status=ImportStatus.RUNNING)
        
        with get_transaction() as conn:
            conn.execute(
                """INSERT INTO import_log 
                   (id, started_at, status)
                   VALUES (?, ?, 'running')""",
                (log.id, log.started_at.isoformat())
            )
        
        return log
    
    def update_log(self, log: ImportLog) -> None:
        """
        Update an existing import log.
        
        Args:
            log: Import log to update
        """
        with get_transaction() as conn:
            conn.execute(
                """UPDATE import_log SET
                   completed_at = ?,
                   status = ?,
                   export_paths = ?,
                   messages_added = ?,
                   messages_skipped = ?,
                   messages_failed = ?,
                   contacts_created = ?,
                   contacts_merged = ?,
                   error_message = ?
                   WHERE id = ?""",
                (
                    log.completed_at.isoformat() if log.completed_at else None,
                    log.status.value,
                    json.dumps(log.export_paths),
                    log.messages_added,
                    log.messages_skipped,
                    log.messages_failed,
                    log.contacts_created,
                    log.contacts_merged,
                    log.error_message,
                    log.id,
                )
            )
    
    def mark_interrupted(self) -> int:
        """
        Close logs left open by an import that the last shutdown cut short.
        
        Call at startup, when no import can be running.
        
        Returns:
            Number of logs closed
        """
        with get_transaction() as conn:
            return conn.execute(
                """UPDATE import_log SET
                   status = 'failed',
                   completed_at = ?,
                   error_message = 'Interrupted: the server stopped during this import'
                   WHERE status IN ('running', 'pending', 'indexing')""",
                (datetime.now(timezone.utc).isoformat(),)
            ).rowcount
    
    def get_current(self) -> Optional[ImportLog]:
        """
        Get currently running import, if any.
        
        Returns:
            Running ImportLog or None
        """
        with get_connection() as conn:
            row = conn.execute(
                """SELECT * FROM import_log 
                   WHERE status = 'running'
                   ORDER BY started_at DESC
                   LIMIT 1"""
            ).fetchone()
            
            if row:
                return self._row_to_log(row)
        
        return None
    
    def get_history(self, limit: int = 20) -> list[ImportLog]:
        """
        Get import history, most recent first.
        
        Args:
            limit: Maximum number of records to return
            
        Returns:
            List of ImportLog records
        """
        with get_connection() as conn:
            rows = conn.execute(
                """SELECT * FROM import_log
                   ORDER BY datetime(started_at) DESC, started_at DESC
                   LIMIT ?""",
                (limit,)
            ).fetchall()
            
            return [self._row_to_log(row) for row in rows]
    
    def get_log(self, import_id: str) -> Optional[ImportLog]:
        """
        Get a specific import log by ID.
        
        Args:
            import_id: UUID of the import log
            
        Returns:
            ImportLog or None if not found
        """
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM import_log WHERE id = ?",
                (import_id,)
            ).fetchone()
            
            if row:
                return self._row_to_log(row)
        
        return None
    
    def _row_to_log(self, row) -> ImportLog:
        """
        Convert database row to ImportLog model.
        
        Args:
            row: Database row with import_log columns
            
        Returns:
            ImportLog instance
        """
        return ImportLog(
            id=row['id'],
            started_at=datetime.fromisoformat(row['started_at']) if row['started_at'] else None,
            completed_at=datetime.fromisoformat(row['completed_at']) if row['completed_at'] else None,
            status=ImportStatus(row['status']),
            export_paths=json.loads(row['export_paths']) if row['export_paths'] else [],
            messages_added=row['messages_added'] or 0,
            messages_skipped=row['messages_skipped'] or 0,
            messages_failed=row['messages_failed'] or 0,
            contacts_created=row['contacts_created'] or 0,
            contacts_merged=row['contacts_merged'] or 0,
            error_message=row['error_message'],
        )

