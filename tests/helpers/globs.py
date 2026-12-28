"""Decide what the real Immich command line tool leaves out."""

import re
from typing import List


def expand_braces(pattern: str) -> List[str]:
    """Return the patterns that "{a,b}" stands for."""
    start = pattern.find("{")
    if start < 0:
        return [pattern]
    depth, parts, begin = 0, [], start + 1
    for i in range(start, len(pattern)):
        if pattern[i] == "{":
            depth += 1
        elif pattern[i] == "}":
            depth -= 1
        if (pattern[i] == "," and depth == 1) or depth == 0:
            parts.append(pattern[begin:i])
            begin = i + 1
        if depth == 0:
            rest = pattern[i + 1 :]
            return [e for part in parts for e in expand_braces(pattern[:start] + part + rest)]
    return [pattern]


def is_left_out(path: str, ignored: List[str]) -> bool:
    """Whether the tool skips a file. path is relative to the uploaded folder.

    The tool only keeps the last --ignore, and puts "**/" in front of it.
    """
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    for pattern in expand_braces(f"**/{ignored[-1]}") if ignored else []:
        regex = re.sub(
            r"\*\*/|\*\*|\*|\?|[^*?]+", lambda m: parts.get(m[0]) or re.escape(m[0]), pattern
        )
        if re.fullmatch(regex, path, re.IGNORECASE):
            return True
    return False
