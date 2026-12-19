"""Hard filter: deterministic disqualifier before any LLM scoring.

A job `passes` only if all of the following hold:
  - At least one preferred title matches as a case-insensitive substring of job.title,
    or one of `description_keywords` appears in job.description_md. A seniority
    word alone is not enough: "Senior Solutions Architect" is senior, but it is
    not a "Software Engineer".
  - At least one preferred seniority appears in job.title (case-insensitive),
    unless the seniority list is empty.
  - No `exclude_keywords` appears (case-insensitive) in title or description.
  - Location is acceptable: `job.remote` and `prefs.remote_ok`, OR
    `job.location` substring-matches one of `prefs.locations`, or carries
    LOCAL_EMPLOYER_TAG (an employer the person marked as local). A location
    naming only places abroad ("Remote, Poland") fails, unless the person
    listed a place abroad themselves.
  - Compensation: if `job.comp_max` is known, it must be >= `prefs.comp_floor_usd`.
    Unknown compensation passes (ATS often omits it).
"""

from __future__ import annotations

from shortlist import places
from shortlist.config import Prefs
from shortlist.models import LOCAL_EMPLOYER_TAG, MANUAL_SOURCE, Job


def _ci_any(needles: list[str], haystack: str) -> bool:
    h = haystack.lower()
    return any(n.lower() in h for n in needles if n)


def title_may_fit(title: str, prefs: Prefs) -> bool:
    """Could a job with this title pass `passes`, before its description is known?

    Sources use it to skip fetching details for postings that would only be
    hidden. With description keywords set, any title may still fit.
    """
    if _ci_any(prefs.exclude_keywords, title):
        return False
    if prefs.seniority and not _ci_any(prefs.seniority, title):
        return False  # the seniority gate reads only the title
    if not prefs.titles or prefs.description_keywords:
        return True
    return _ci_any(prefs.titles, title)


def passes(job: Job, prefs: Prefs) -> bool:
    # Someone added this job by hand, so their preferences never hide it.
    if job.source == MANUAL_SOURCE:
        return True
    title = job.title or ""
    desc = job.description_md or ""
    text = f"{title}\n{desc}"

    if _ci_any(prefs.exclude_keywords, text):
        return False

    # A job passes the title check if the titles list is empty, any preferred
    # title is a substring of the job title, OR the description mentions a
    # keyword (for generic titles).
    if (
        prefs.titles
        and not _ci_any(prefs.titles, title)
        and not _ci_any(prefs.description_keywords, desc)
    ):
        return False

    # An empty seniority list turns the gate off, for fields whose titles
    # carry no seniority words (e.g. "French Teacher").
    if prefs.seniority and not _ci_any(prefs.seniority, title):
        return False

    # Beats the local-employer tag: Wellstar is local, its Augusta hospitals aren't.
    if job.location and _ci_any(prefs.exclude_locations, job.location):
        return False

    # "Remote" in the person's locations would otherwise let "Remote, Poland" through.
    if (
        job.location
        and places.outside_us(job.location)
        and not any(places.outside_us(loc) for loc in prefs.locations)
    ):
        return False

    location_ok = (job.remote and prefs.remote_ok) or (
        job.location is not None
        and (_ci_any(prefs.locations, job.location) or LOCAL_EMPLOYER_TAG in job.location)
    )
    if not location_ok:
        return False

    return job.comp_max is None or job.comp_max >= prefs.comp_floor_usd
