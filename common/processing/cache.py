#!/usr/bin/env python3
"""Preprocessing cache management."""

import hashlib
import logging
import shutil
from pathlib import Path
from typing import Any, Optional, Tuple

from common.dedup.config import get_dedup_config

logger = logging.getLogger(__name__)


def get_preprocessing_cache_path(input_dir: Path, processor_name: str) -> Path:
    """Get deterministic cache path for preprocessing a specific export."""
    config = get_dedup_config()
    cache_base = config.preprocessing_cache_dir.resolve()

    # Create deterministic hash from input path.
    #
    # This is used only for generating stable cache directory names (not security).
    # Bandit flags MD5 by default; usedforsecurity=False clarifies intent.
    dir_hash = hashlib.md5(  # nosec B324
        str(input_dir.resolve()).encode(),
        usedforsecurity=False,
    ).hexdigest()[:8]

    # Sanitize processor name for filesystem
    processor_slug = processor_name.lower().replace(" ", "_")

    return cache_base / f"{input_dir.name}_{processor_slug}_{dir_hash}"


def is_preprocessing_cache_valid(cache_path: Path) -> bool:
    """Return True if cache has metadata.json.

    The preprocessed cache uses source_path entries in metadata.json that
    point to original files. There is no media/ directory in the cache.
    """
    if not cache_path.exists():
        return False

    metadata_file = cache_path / "metadata.json"
    return metadata_file.exists()


def prepare_working_dir(
    processor: Any, export_dir: Path, threads: Optional[int] = None
) -> Tuple[Path, bool]:
    """Return the directory a processor should read, preprocessing it if needed.

    Args:
        processor: Processor that will handle the export.
        export_dir: Path to the export.
        threads: Number of threads for preprocessing.

    Returns:
        Tuple of (working_dir, created). working_dir is export_dir itself when it is
        already preprocessed; created is True if preprocessing ran just now.

    Raises:
        RuntimeError: If preprocessing fails.
    """
    if not processor.needs_preprocessing(str(export_dir)):
        return export_dir, False

    name = processor.get_name()
    cache_path = get_preprocessing_cache_path(export_dir, name)
    if is_preprocessing_cache_valid(cache_path):
        logger.debug("Using cached preprocessing: %s (%s)", export_dir.name, name)
        return cache_path, False

    logger.info("Preprocessing: %s (%s)", export_dir.name, name)
    cache_path.mkdir(parents=True, exist_ok=True)
    working_dir = processor.preprocess(
        str(export_dir), str(cache_path), threads=threads
    )
    if not working_dir:
        raise RuntimeError(f"Preprocessing failed: {export_dir.name} ({name})")
    return Path(working_dir), True


def cleanup_preprocessing_cache() -> None:
    """Clean up preprocessing cache (respects DISABLE_PREPROCESSING_CLEANUP env var)."""
    from common.config.runtime import should_cleanup_preprocessing

    config = get_dedup_config()
    cache_dir = config.preprocessing_cache_dir.resolve()

    if not cache_dir.exists():
        return

    if should_cleanup_preprocessing():
        logger.debug("Cleaning up preprocessing cache: %s", cache_dir)
        shutil.rmtree(cache_dir)
    else:
        logger.info("Preserving preprocessing cache (cleanup disabled): %s", cache_dir)
