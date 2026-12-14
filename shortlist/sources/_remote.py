"""Decide whether a posting is remote from what the posting itself says.

Job APIs without a remote filter (Jooble, Adzuna) are searched for
"<query> remote", which also finds on-site jobs that mention the word
anywhere. Trusting the search would mark a Los Angeles classroom aide as
remote, so the flag comes from the title, location and description instead.
"""

from __future__ import annotations

import re

_REMOTE = re.compile(
    r"\b(remote|work[- ]from[- ]home|wfh|telework\w*|telecommut\w*)\b", re.IGNORECASE
)
_NOT_REMOTE = re.compile(r"\b(not|no|non)[- ](a[- ])?remote\b", re.IGNORECASE)


def says_remote(title: str, location: str, description: str = "") -> bool:
    """True when the posting says it is remote; a description saying it is
    *not* remote only counts against it when the title and location are silent."""
    if _REMOTE.search(title) or _REMOTE.search(location):
        return True
    return bool(_REMOTE.search(description)) and not _NOT_REMOTE.search(description)
