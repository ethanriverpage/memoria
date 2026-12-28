"""Progress tracking for import pipeline."""

import threading
from typing import Optional

from viewer.processors.types import ImportProgress


class ProgressTracker:
    """
    Thread-safe progress tracking for the import pipeline.
    
    Tracks current phase, export progress, and message statistics.
    """
    
    def __init__(self):
        self._lock = threading.Lock()
        self._phase = "idle"
        self._current_export: Optional[str] = None
        self._current_platform: Optional[str] = None
        
        self._total_exports = 0
        self._completed_exports = 0
        
        self._messages_total = 0
        self._messages_processed = 0
        self._messages_added = 0
        self._messages_skipped = 0
        self._messages_failed = 0
        self._contacts_created = 0
        
        # Index progress
        self._index_current = 0
        self._index_total = 0
    
    def set_phase(self, phase: str) -> None:
        """
        Set current phase.
        
        Args:
            phase: Phase name (scanning, importing, indexing, complete)
        """
        with self._lock:
            self._phase = phase
    
    def set_current_export(self, export_path: str, platform: Optional[str] = None) -> None:
        """
        Set currently processing export.
        
        Args:
            export_path: Path to current export being processed
            platform: Platform of that export
        """
        with self._lock:
            self._current_export = export_path
            self._current_platform = platform
    
    def set_totals(self, total_exports: int, total_messages: int) -> None:
        """
        Set total counts for progress calculation.
        
        Args:
            total_exports: Number of exports to process
            total_messages: Estimated total messages
        """
        with self._lock:
            self._total_exports = total_exports
            self._messages_total = total_messages
    
    def complete_export(self) -> None:
        """Mark current export as complete."""
        with self._lock:
            self._completed_exports += 1
    
    def increment_added(self) -> None:
        """Increment messages added counter."""
        with self._lock:
            self._messages_added += 1
            self._messages_processed += 1
    
    def increment_skipped(self) -> None:
        """Increment messages skipped counter."""
        with self._lock:
            self._messages_skipped += 1
            self._messages_processed += 1
    
    def increment_failed(self) -> None:
        """Increment messages failed counter."""
        with self._lock:
            self._messages_failed += 1
            self._messages_processed += 1
    
    def mark_added_as_failed(self, count: int) -> None:
        """Recount messages that were queued as added but could not be written."""
        with self._lock:
            self._messages_added -= count
            self._messages_failed += count
    
    def increment_contacts(self) -> None:
        """Increment contacts created counter."""
        with self._lock:
            self._contacts_created += 1
    
    def set_index_progress(self, current: int, total: int) -> None:
        """
        Set indexing progress.
        
        Args:
            current: Current chunks indexed
            total: Total chunks to index
        """
        with self._lock:
            self._index_current = current
            self._index_total = total
    
    def get_current(self) -> ImportProgress:
        """
        Get current progress snapshot.
        
        Returns:
            ImportProgress with current state
        """
        with self._lock:
            return ImportProgress(
                phase=self._phase,
                current_export=self._current_export,
                current_platform=self._current_platform,
                total_exports=self._total_exports,
                completed_exports=self._completed_exports,
                messages_processed=self._messages_processed,
                messages_total=self._messages_total,
                messages_added=self._messages_added,
                messages_skipped=self._messages_skipped,
                messages_failed=self._messages_failed,
                contacts_created=self._contacts_created,
                index_current=self._index_current,
                index_total=self._index_total,
            )
    
    def reset(self) -> None:
        """Reset all counters."""
        with self._lock:
            self._phase = "idle"
            self._current_export = None
            self._current_platform = None
            self._total_exports = 0
            self._completed_exports = 0
            self._messages_total = 0
            self._messages_processed = 0
            self._messages_added = 0
            self._messages_skipped = 0
            self._messages_failed = 0
            self._contacts_created = 0
            self._index_current = 0
            self._index_total = 0

