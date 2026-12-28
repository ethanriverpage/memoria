"""Let a caller follow what the processors are doing.

Processors report through the shared progress bars and summary panel. This module
passes the same numbers to a listener, if one is set for the current thread.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Optional, Protocol


class ActivityListener(Protocol):
    """Receives progress and results. Its methods must never raise."""

    def on_progress(
        self, step: str, action: str, done: int, total: Optional[int]
    ) -> None:
        """Report how far a step is. total is None if it isn't known."""

    def on_summary(self, success: int, failed: int, total: int) -> None:
        """Report how many files a processor handled."""


_listener: ContextVar[Optional[ActivityListener]] = ContextVar(
    "activity_listener", default=None
)


def current_listener() -> Optional[ActivityListener]:
    """Return the listener of the current thread, if there is one."""
    return _listener.get()


@contextmanager
def listening(listener: Optional[ActivityListener]) -> Iterator[None]:
    """Send activity to a listener for the duration of a with block."""
    token = _listener.set(listener)
    try:
        yield
    finally:
        _listener.reset(token)
