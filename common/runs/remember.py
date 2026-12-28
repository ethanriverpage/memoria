"""Learn which processed files are in Immich already."""

import logging
import sqlite3
from pathlib import Path

from common.files.scanner import iter_all_files
from common.output.progress import progress_bar
from common.runs.events import EventSink, report_activity
from common.runs.options import RunResult
from common.upload.immich_api import ImmichAPIClient, ImmichAPIError
from common.upload.media_hash import PHASE_UPLOAD, read_media
from common.upload.memory import Confirmed
from common.upload.new_files import checksums, open_memory

logger = logging.getLogger(__name__)

# Stored after each of these, so that an interrupted run keeps what it found
_BATCH_SIZE = 500


def remember_uploaded(
    path: Path, url: str, key: str, threads: int, events: EventSink
) -> RunResult:
    """Remember the files below a folder that Immich already has.

    Compares SHA-1 checksums, so only files that were uploaded as they are count. This
    includes the "issues" folders, as some of those files are uploaded by hand.
    Changes nothing in Immich or in the folder. Can be repeated.

    Args:
        path: Processed output, or a folder with several of them.
        url: Immich server URL.
        key: Immich API key.
        threads: Number of threads.
        events: Receives the progress.

    Returns:
        The number of files that Immich has.
    """
    if not path.is_dir():
        logger.error("Processed output directory does not exist: %s", path)
        return RunResult(unit="file", reason="input_not_found")

    found = new = 0
    client = ImmichAPIClient(url, key)
    try:
        extensions = set(client.get_media_extensions())
        files = [p for p in iter_all_files(path) if p.suffix.lower() in extensions]
        batches = [
            files[i : i + _BATCH_SIZE] for i in range(0, len(files), _BATCH_SIZE)
        ]
        memory = open_memory(client, url)
        try:
            with report_activity(events, export=None, processor=None):
                for batch in _by_file(batches):
                    sha1s = checksums(batch, threads)
                    existing = client.find_by_checksum(list(sha1s.values()))
                    uploaded = [p for p in batch if sha1s.get(p) in existing]
                    media = read_media(uploaded, threads, show_progress=False)
                    confirmed = [
                        Confirmed(media_hash, sha1s[p], existing[sha1s[p]].id)
                        for p in uploaded
                        if (media_hash := media[p].hash)
                    ]
                    new += memory.remember(confirmed, uploaded_now=False)
                    found += len(uploaded)
        finally:
            memory.close()
    except (ImmichAPIError, ValueError) as e:
        logger.error("Immich could not say which files it has: %s", e)
        return RunResult(succeeded=found, unit="file", reason="immich_unavailable")
    except (OSError, sqlite3.Error) as e:
        logger.error("Could not remember uploads: %s", e)
        return RunResult(succeeded=found, unit="file", reason="memory_unavailable")

    logger.info(
        "Immich has %d of %d files. %d were not remembered yet.", found, len(files), new
    )
    return RunResult(succeeded=found, unit="file")


def _by_file(batches):
    """Show the progress in files, not in batches."""
    total = sum(map(len, batches))
    bar = progress_bar(range(total), PHASE_UPLOAD, "Looking for files in Immich", total)
    for batch in batches:
        yield batch
        for _ in batch:
            next(bar)
    bar.close()
