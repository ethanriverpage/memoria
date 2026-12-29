"""Show the log of a run without the text of messages.

Logs name files, conversations and albums. Texts can only get in with the output of
other programs, which show the captions they were given: such output has several lines,
or is a command. So only the first line of every entry is shown, and no commands.
"""

import re
from pathlib import Path
from typing import Dict, Iterator, Optional

# As in common.output.logging
_ENTRY = re.compile(r"\d\d:\d\d:\d\d - [\w.]+ - [A-Z]+ - ")
# Logs of earlier versions have the caption in this command
_COMMAND = re.compile(r"( - Pass \d command: ).*", re.DOTALL)


def find_log(folder: Path, run_id: str) -> Optional[Path]:
    """Return the log in the folder of a run, or None if it has none."""
    return max((folder / "logs").glob(f"{run_id}_*.memoria.log"), default=None)


def read_log(path: Path, replacements: Dict[str, str]) -> Iterator[str]:
    """Read the lines of a log that can be shown.

    Args:
        path: The log.
        replacements: What to show in place of paths and secrets.
    """
    # The longest first, as folders can be inside of each other
    ordered = sorted(filter(None, replacements), key=len, reverse=True)
    pattern = re.compile("|".join(map(re.escape, ordered))) if ordered else None
    left_out = 0
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if not _ENTRY.match(line):
                left_out += 1
                continue
            if left_out:
                yield _describe_gap(left_out)
                left_out = 0
            line = _COMMAND.sub(r"\1[left out]", line.rstrip("\n"))
            if pattern:
                line = pattern.sub(lambda match: replacements[match[0]], line)
            yield f"{line}\n"
    if left_out:
        yield _describe_gap(left_out)


def _describe_gap(count: int) -> str:
    return f"         [{count} more line{'s' if count > 1 else ''} left out]\n"
