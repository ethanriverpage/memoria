"""What a run should do, and how it went."""

import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple


# Lets the program that starts memoria choose the ID of the run
RUN_ID_VARIABLE = "MEMORIA_RUN_ID"


def new_run_id() -> str:
    """Return a unique ID for a run, or the one chosen by the program that started it.

    The site calls its checks check_... instead of run_...
    """
    chosen = os.environ.get(RUN_ID_VARIABLE, "")
    if re.fullmatch(r"(run|check)_[0-9a-f]{12}", chosen):
        return chosen
    return f"run_{uuid.uuid4().hex[:12]}"


@dataclass
class RunOptions:
    """Everything that decides what a run does.

    Set exactly one of input_dir, originals, upload_only, remember_uploaded,
    check_uploaded and find_copies. Options left at None are read from the environment,
    or else get the defaults of the command line.

    Attributes:
        input_dir: One export to process.
        originals: Folder whose subfolders are exports to process.
        upload_only: Processed output to upload, without processing anything.
        remember_uploaded: Processed output to compare with Immich, without uploading.
        check_uploaded: Processed output to look up in Immich, without changing anything.
        check_names: With check_uploaded, file that gets the names of the files that
            are missing, unreadable or not in their album.
        find_copies: Processed output whose extra copies in Immich should be found.
        move_to_trash: With find_copies, the number of copies to move to the trash.
        output: Base output folder.
        processor: Only run the processor with this name (case-insensitive).
        parallel: Process several exports at once. Needs originals.
        threads: Threads for work within one export.
        verbosity: 1 or more also writes a log file for each export.
        skip_upload: Don't upload to Immich.
        skip_uploaded: Don't upload photos and videos that are in Immich already.
        immich_url: Immich server URL.
        immich_key: Immich API key. Left out of the repr, so it can't be logged.
        immich_concurrency: Number of uploads at once.
        immich_tag_platforms: Tag uploaded files with their platform.
        log_file: Log file that worker processes write to as well.
        run_id: Unique ID of the run.
    """

    input_dir: Optional[str] = None
    originals: Optional[str] = None
    upload_only: Optional[str] = None
    remember_uploaded: Optional[str] = None
    check_uploaded: Optional[str] = None
    check_names: Optional[str] = None
    find_copies: Optional[str] = None
    move_to_trash: Optional[int] = None
    output: Optional[str] = None
    processor: Optional[str] = None
    parallel: bool = False
    threads: Optional[int] = None
    verbosity: int = 0
    skip_upload: bool = False
    skip_uploaded: bool = True
    immich_url: Optional[str] = None
    immich_key: Optional[str] = field(default=None, repr=False)
    immich_concurrency: Optional[int] = None
    immich_tag_platforms: Optional[bool] = None
    log_file: Optional[Path] = None
    run_id: str = field(default_factory=new_run_id)


@dataclass
class RunResult:
    """How a run went.

    Attributes:
        succeeded: Number of units that succeeded.
        failed: Number of units that failed. Decides whether the run is ok.
        unit: What succeeded and failed count: "export", "processor" (when removing
            duplicates across processors), "upload" (upload_only) or "file"
            (remember_uploaded, check_uploaded and find_copies).
        results: (name, status) of each unit.
        uploads_succeeded: Number of albums uploaded.
        uploads_failed: Number of albums that could not be uploaded completely.
            Doesn't make the run fail, except with upload_only.
        interrupted: The user stopped the run.
        reason: Short code for why the run could not start, such as
            "input_not_found".
    """

    succeeded: int = 0
    failed: int = 0
    unit: str = "export"
    results: List[Tuple[str, str]] = field(default_factory=list)
    uploads_succeeded: int = 0
    uploads_failed: int = 0
    interrupted: bool = False
    reason: Optional[str] = None

    @property
    def ok(self) -> bool:
        """Whether the command line should report success."""
        return self.failed == 0 and self.reason is None

    @property
    def status(self) -> str:
        """The outcome in one word: succeeded, failed or interrupted."""
        if self.interrupted:
            return "interrupted"
        return "succeeded" if self.ok else "failed"
