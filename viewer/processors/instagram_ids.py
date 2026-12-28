"""What stays the same about an Instagram conversation from export to export."""

import re
from datetime import date
from typing import Optional

# Folders are named {name}_{thread number}. The name changes whenever the person
# or group changes theirs, the number never does. Usernames can end in "_" and
# digits too, such as alex_2004 or alex_19990412, and not every folder has a
# number. So only 10 digits or more count: longer than a year, a date or a
# birthday. If a username does end in that many digits, nothing is lost: another
# conversation would need the same 10 digits to be taken for this one.
_THREAD_NUMBER = re.compile(r"(?:^|_)([0-9]{10,})$")
_SHORT_NUMBER = re.compile(r"_[0-9]{1,9}$")

DELETED_USER = "deleted_user:"

_DATE = re.compile(r"(?<!\d)(20\d\d)[-_]?(\d\d)[-_]?(\d\d)(?!\d)")


def conversation_id(folder_name: str) -> str:
    """Return the thread number of a folder, or its whole name without one."""
    match = _THREAD_NUMBER.search(folder_name)
    return match.group(1) if match else folder_name


def has_short_number(folder_name: str) -> bool:
    """Whether a folder ends in a number that is too short to be trusted."""
    return bool(_SHORT_NUMBER.search(folder_name))


def deleted_user_id(conversation: str) -> str:
    """Return the identifier of "Instagram User" in a conversation."""
    return f"{DELETED_USER}{conversation}"


def date_in_name(folder_name: str) -> Optional[str]:
    """Return the date in the name of an export, such as instagram-sam-20240115."""
    for year, month, day in reversed(_DATE.findall(folder_name)):
        try:
            return date(int(year), int(month), int(day)).isoformat()
        except ValueError:
            continue
    return None
