"""Suggest job titles to add to a person's prefs.

Employers often use generic titles ("Systems Analyst III") for the roles a
person wants. The titles of jobs they acted on, and of jobs kept only by a
description keyword, are good candidates for their title list.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from shortlist.config import Prefs
from shortlist.models import Job, JobStatus
from shortlist.ranker.hard_filter import passes

ACTED_STATUSES: frozenset[JobStatus] = frozenset(
    {"tailored", "applied", "screen", "interview", "offer"}
)

# Text after " - " or " | " is usually a location, shift or team.
_SUFFIX = re.compile(r"\s+[-\u2013|]\s+.*$")  # hyphen, en dash or pipe
_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
# Only a leading seniority word and a trailing level are noise; "Tier 3" or
# "Windows 10" inside a title are real content.
_LEADING = re.compile(r"^(?:(?:sr|jr|senior|junior)\b\.?\s*)+", re.IGNORECASE)
_TRAILING_LEVEL = re.compile(r"\s*\b(?:level\s+)?(?:i{1,3}|iv|v|\d+)$", re.IGNORECASE)
# One word this broad says nothing about the role.
_GENERIC = frozenset(
    {
        "administrator",
        "analyst",
        "architect",
        "associate",
        "consultant",
        "coordinator",
        "developer",
        "director",
        "engineer",
        "lead",
        "manager",
        "specialist",
        "technician",
    }
)


def normalize_title(title: str) -> str:
    """The title without a leading seniority word, trailing level, parentheses
    or a trailing " - ..." part."""
    text = _BRACKETS.sub(" ", _SUFFIX.sub("", title.strip()))
    text = _LEADING.sub("", re.sub(r"\s+", " ", text).strip())
    # A level can end any comma part: "Systems Analyst II, Imaging".
    parts = (_TRAILING_LEVEL.sub("", part.strip()) for part in text.split(","))
    return ", ".join(p for p in parts if p).strip(" -/|")


def suggest_titles(jobs: Iterable[Job], prefs: Prefs) -> list[str]:
    """Normalized titles of acted-on jobs and jobs passing only by a description
    keyword, minus those an existing title already matches. Sorted, no duplicates."""
    titles_only = prefs.model_copy(update={"description_keywords": []})
    known = [t.lower() for t in prefs.titles]
    found: dict[str, str] = {}
    for job in jobs:
        acted = job.status in ACTED_STATUSES
        if not acted and not (passes(job, prefs) and not passes(job, titles_only)):
            continue
        title = normalize_title(job.title)
        if title.lower() in _GENERIC:
            continue
        if title and not any(k in title.lower() for k in known):
            found.setdefault(title.lower(), title)
    return sorted(found.values(), key=str.lower)
