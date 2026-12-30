"""Check after each export that all of its media is accounted for."""

import logging
import shutil
from pathlib import Path
from typing import List, Optional, Sequence, Type

from common.dedup.config import get_dedup_config
from common.failures.accounting import (
    EMOJI,
    LINK_PREVIEW,
    PROFILE_PICTURE,
    CheckResult,
    ExportCheck,
)
from common.failures.outcomes import Outcomes
from common.output.paths import build_processor_output_path
from common.preprocess import discord_chat_exporter, snapchat_zips
from common.processing.cache import get_preprocessing_cache_path
from common.runs.events import EventSink, report_activity
from processors.base import ProcessorBase

logger = logging.getLogger(__name__)

_DISCORD_PICTURES = {
    discord_chat_exporter.EMOJI: EMOJI,
    discord_chat_exporter.PREVIEW: LINK_PREVIEW,
    discord_chat_exporter.PROFILE: PROFILE_PICTURE,
}


def check_exports(
    exports: Sequence[Path],
    processors: Sequence[Type[ProcessorBase]],
    outcomes: Outcomes,
    output: Optional[str],
    events: EventSink,
    *,
    failed: bool,
    folder: Optional[Path] = None,
) -> Optional[CheckResult]:
    """Compare exports with what became of their files, once all processors are done.

    Call it before the files that processors unpacked are deleted. A problem with the
    check never stops the run.

    Args:
        exports: One export, or several that were processed together.
        processors: All processors that handled them.
        outcomes: What became of the files.
        output: Output folder of the run, or None for the default ones.
        events: Receives the result.
        failed: Whether a processor failed. Files are listed but not copied then, as
            that could be the whole export.
        folder: Folder that gets the issues (default: that of the account).

    Returns:
        The result, or None if there is nothing to compare or the check failed
    """
    # Nobody knows what the original of a preprocessed export had
    exports = [
        export
        for export in exports
        if any(processor.needs_preprocessing(str(export)) for processor in processors)
    ]
    if not exports:
        return None
    info = processors[0].get_output_info()
    if folder is None and output:
        folder = Path(build_processor_output_path(info, str(exports[0]), output))
    elif folder is None:
        folder = Path(processors[0].get_default_output()).parent
    names = [export.name for export in exports]
    try:
        check = ExportCheck(
            folder, _report_name(names), info.platform, export_dir=exports[0]
        )
        skip = (Path(output),) if output else ()
        with report_activity(events, export=names[0], processor=None):
            for export in exports:
                left_out = {}
                if info.platform == "Discord":
                    others = discord_chat_exporter.find_other_pictures(export)
                    left_out = {p: _DISCORD_PICTURES[k] for p, k in others.items()}
                check.look_at(
                    export, outcomes, copy=not failed, skip=skip, left_out=left_out
                )
                for unpacked in _find_unpacked(export, processors):
                    check.look_at(
                        unpacked, outcomes, export=export.name, copy=not failed
                    )
                if info.platform == "Snapchat":
                    _look_into_zips(check, export, outcomes)
        result = check.finish()
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Can't check whether all files are accounted for")
        events.emit("export_checked", exports=names, status="failed")
        return None
    events.emit(
        "export_checked",
        exports=names,
        status="incomplete" if failed or result.unreadable_folders else "complete",
        unaccounted=result.unaccounted,
        unreadable_folders=result.unreadable_folders,
        left_out=result.left_out,
    )
    return result


def _report_name(exports: List[str]) -> str:
    # The names of all of them could be too long
    return exports[0] if len(exports) == 1 else f"{exports[0]}_and_{len(exports) - 1}"


def _find_unpacked(
    export: Path, processors: Sequence[Type[ProcessorBase]]
) -> List[Path]:
    """Return the folders that processors unpacked the zips of an export to."""
    found = [
        get_preprocessing_cache_path(export, processor.get_name()) / "unpacked"
        for processor in processors
    ]
    return [path for path in found if path.is_dir()]


def _look_into_zips(check: ExportCheck, export: Path, outcomes: Outcomes) -> None:
    """Check the media in Snapchat's zips that no processor unpacks."""
    target = (
        get_dedup_config().preprocessing_cache_dir.resolve() / f"{export.name}_unread"
    )
    shutil.rmtree(target, ignore_errors=True)
    try:
        if snapchat_zips.unpack_unread_media(export, target):
            check.look_at(target, outcomes, export=export.name)
    finally:
        shutil.rmtree(target, ignore_errors=True)
