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
# Seniority and level words: "Sr.", "Senior", "Level 2", "III", "2".
_NOISE = re.compile(
    r"\b(?:sr|jr|senior|junior)\b\.? | \blevel\s+\w+\b | \b(?:i{1,3}|iv|v)\b | \b\d+\b",
    re.IGNORECASE | re.VERBOSE,
)


def normalize_title(title: str) -> str:
    """The title without seniority, level, parentheses or a trailing " - ..." part."""
    text = _SUFFIX.sub("", title.strip())
    text = _NOISE.sub(" ", _BRACKETS.sub(" ", text))
    text = re.sub(r"\s+", " ", text).replace(" ,", ",")
    return text.strip(" ,-/|")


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
        if title and not any(k in title.lower() for k in known):
            found.setdefault(title.lower(), title)
    return sorted(found.values(), key=str.lower)
