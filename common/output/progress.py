#!/usr/bin/env python3
"""
Unified progress bar utilities for consistent UX across all processors.

Provides standardized progress bar formatting with phase prefixes to clearly
indicate which stage of processing is active. Uses Rich for styled terminal output.
"""

from concurrent.futures import as_completed, Future
from typing import Any, Dict, Generator, Iterable, List, Optional, TypeVar

from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

from common.output.activity import current_listener
from common.output.console import console, is_subprocess

# Phase constants for consistent naming
PHASE_PREPROCESS = "Preprocess"
PHASE_PROCESS = "Process"
PHASE_EXIF = "EXIF"
PHASE_CATALOG = "Catalog"
PHASE_DEDUP = "Dedup"

T = TypeVar("T")

_last_progress: Optional[Progress] = None


def _create_progress() -> Progress:
    """Create a Progress instance with standard columns.

    Returns:
        Configured Progress instance with spinner, description, bar, and timing.
        In subprocess workers, returns a disabled Progress to prevent interleaving.
    """
    global _last_progress

    # Rich allows one live display at a time. A bar whose loop was abandoned by an
    # error stays live, and would make every later step fail as well.
    if _last_progress is not None:
        _last_progress.stop()

    _last_progress = Progress(
        SpinnerColumn(),
        TextColumn("[bold blue]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn("[dim]|[/]"),
        TimeElapsedColumn(),
        TextColumn("[dim]<[/]"),
        TimeRemainingColumn(),
        console=console,
        transient=False,
        disable=is_subprocess(),
    )
    return _last_progress


def _report(phase: str, action: str, done: int, total: Optional[int]) -> None:
    """Pass progress on to whoever follows this run, if anyone does."""
    listener = current_listener()
    if listener is not None:
        listener.on_progress(phase, action, done, total)


def progress_bar(
    iterable: Iterable[T],
    phase: str,
    action: str,
    total: Optional[int] = None,
) -> Generator[T, None, None]:
    """Wrap iterable with standardized progress bar.

    Args:
        iterable: The iterable to wrap
        phase: Phase name (use PHASE_* constants)
        action: Action description (e.g., "Creating files")
        total: Total count if known

    Yields:
        Items from the iterable with progress updates
    """
    description = f"[{phase}] {action}"

    # Convert to list if we need to count and no total provided
    if total is None:
        items = list(iterable)
        total = len(items)
    else:
        items = iterable

    with _create_progress() as progress:
        task = progress.add_task(description, total=total)
        _report(phase, action, 0, total)
        for done, item in enumerate(items, 1):
            yield item
            progress.advance(task)
            _report(phase, action, done, total)


def futures_progress(
    futures_dict: Dict[Future, Any],
    phase: str,
    action: str,
    batched: bool = False,
) -> Generator[Future, None, None]:
    """Progress bar for concurrent.futures.as_completed pattern.

    Args:
        futures_dict: Dictionary mapping futures to identifiers
        phase: Phase name (use PHASE_* constants)
        action: Action description (e.g., "Parsing albums")
        batched: Each identifier is a list of items. The bar counts batches, but
            listeners are told about items.

    Yields:
        Completed futures with progress updates
    """
    description = f"[{phase}] {action}"
    total = len(futures_dict)

    sizes = {f: len(ids) if batched else 1 for f, ids in futures_dict.items()}
    total_items = sum(sizes.values())
    done = 0

    with _create_progress() as progress:
        task = progress.add_task(description, total=total)
        _report(phase, action, done, total_items)
        for future in as_completed(futures_dict):
            yield future
            progress.advance(task)
            done += sizes[future]
            _report(phase, action, done, total_items)


def chunked_progress(
    items: List[T],
    chunk_size: int,
    phase: str,
    action: str,
) -> Generator[List[T], None, None]:
    """Yield chunks with progress bar for batch processing.

    Args:
        items: List of items to chunk
        chunk_size: Size of each chunk
        phase: Phase name (use PHASE_* constants)
        action: Action description (e.g., "Writing metadata")

    Yields:
        Chunks of items with progress bar updates
    """
    chunks = [items[i : i + chunk_size] for i in range(0, len(items), chunk_size)]
    description = f"[{phase}] {action}"

    with _create_progress() as progress:
        task = progress.add_task(description, total=len(chunks))
        done = 0
        _report(phase, action, done, len(items))
        for chunk in chunks:
            yield chunk
            progress.advance(task)
            done += len(chunk)
            _report(phase, action, done, len(items))


def streaming_progress(
    iterable: Iterable[T],
    phase: str,
    action: str,
    total: Optional[int] = None,
) -> Generator[T, None, None]:
    """Wrap an iterable with a progress bar without materializing it.

    Unlike progress_bar(), this function does not convert the iterable to a list
    when total is unknown. This is important for large directory scans where we
    want a single-pass iterator.

    Args:
        iterable: The iterable to wrap
        phase: Phase name (use PHASE_* constants)
        action: Action description (e.g., "Scanning orphaned media")
        total: Total count if known. If None, the progress bar is indeterminate.

    Yields:
        Items from the iterable with progress updates
    """
    description = f"[{phase}] {action}"

    with _create_progress() as progress:
        task = progress.add_task(description, total=total)
        _report(phase, action, 0, total)
        for done, item in enumerate(iterable, 1):
            yield item
            progress.advance(task)
            _report(phase, action, done, total)
