"""Decide whether a posting is remote from what the posting itself says.

Job APIs without a remote filter (Jooble, Adzuna) are searched for
"<query> remote", which also finds on-site jobs that mention the word
anywhere. Trusting the search would mark a Los Angeles classroom aide as
remote, so the flag comes from the posting instead:

- a title or location that mentions remote / work from home counts, and so
  does a location in employers' own words for it ("Home based - Americas",
  Cloudflare's "Distributed", "Anywhere"), which in a title mean other things;
- a description counts only for explicit phrases ("fully remote", "remote
  position", "work from home"). Descriptions say "remote" for many other
  reasons ("exposure may range from remote to frequent", "no remote
  opportunities", "remote video calls"), and Jooble's snippets highlight the
  search word, so a bare mention there means nothing.
"""

from __future__ import annotations

import re

_TAG = re.compile(r"<[^>]+>")
_REMOTE_WORD = re.compile(
    r"\b(remote|work[- ]from[- ]home|wfh|telework\w*|telecommut\w*)\b", re.IGNORECASE
)
_REMOTE_PLACE = re.compile(r"\b(home[- ]based|distributed|anywhere)\b", re.IGNORECASE)
_REMOTE_PHRASE = re.compile(
    r"\b(fully|100\s*%|completely|entirely|100 percent)\s+remote\b"
    r"|\bremote[- ]first\b"
    r"|\bremote\s+(position|role|job|opportunity|work|employee)\b"
    r"|\bwork[- ]from[- ]home\b",
    re.IGNORECASE,
)
_NOT_REMOTE = re.compile(r"\b(not|no|non)[- ](a[- ])?remote\b", re.IGNORECASE)


def says_remote(title: str, location: str, description: str = "") -> bool:
    """True when the title or location says remote, or the description says so plainly."""
    if _REMOTE_WORD.search(title) or _REMOTE_WORD.search(location):
        return True
    if _REMOTE_PLACE.search(location):
        return True
    text = " ".join(_TAG.sub(" ", description).split())
    return bool(_REMOTE_PHRASE.search(text)) and not _NOT_REMOTE.search(text)
