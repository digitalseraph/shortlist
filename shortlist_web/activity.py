"""The activity panel: what is running for a person, or what last ran.

Built from the `task_runs` table, which every process (web, TUI, CLI) writes,
plus this process's run claims, which cover the moment between a button
press and the background task writing its run row.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from shortlist.profiles import Profile
from shortlist.sources.catalog import CATALOG
from shortlist.store import progress, runs

# The button names, so the panel speaks the same words as the button pressed.
RUNNING = {
    "fetch": "Finding new jobs",
    "rank": "Scoring jobs",
    "rerank": "Double-checking jobs with AI",
    "tailor": "Writing a tailored resume",
}
DONE = {
    "fetch": "Finished finding new jobs",
    "rank": "Finished scoring jobs",
    "rerank": "Finished the AI double-check",
    "tailor": "Finished the tailored resume",
}
STOPPED = {
    "fetch": "Stopped finding new jobs",
    "rank": "Stopped scoring jobs",
    "rerank": "Stopped the AI double-check",
    "tailor": "Stopped the tailored resume",
}
LAST = {
    "fetch": "Last job search",
    "rank": "Last scoring",
    "rerank": "Last AI double-check",
    "tailor": "Last tailoring",
}

_SOURCES_TOTAL = re.compile(r"^fetch: (\d+) sources configured")
_SOURCE_DONE = re.compile(r"^fetch\[[^\]]+\]: (\+\d+ jobs|error|banned|cooled)")
_RECENT = 5

_NAMES = {info.key: info.label for info in CATALOG}
# What one progress step of a source is, singular and plural. Default: a search.
_COMPANY = ("company", "companies")
_REQUEST = ("request", "requests")
_UNITS = {
    "greenhouse": _COMPANY,
    "lever": _COMPANY,
    "ashby": _COMPANY,
    "workable": _COMPANY,
    "smartrecruiters": _COMPANY,
    "welcometothejungle": _COMPANY,
    "applitrack": ("district", "districts"),
    "rss": ("feed", "feeds"),
    "remotive": _REQUEST,
    "remoteok": _REQUEST,
    "hn_who_hiring": _REQUEST,
    "weworkremotely": _REQUEST,
    "jobspresso": _REQUEST,
    "virtualvocations": _REQUEST,
    "workingnomads": _REQUEST,
    "powertofly": _REQUEST,
    "workatastartup": _REQUEST,
}
_SEARCH = ("search", "searches")


@dataclass(frozen=True)
class SourceBar:
    """One source's row in the Jobs page's progress list."""

    key: str
    name: str
    state: str  # see shortlist.store.progress.STATES
    done: int
    total: int | None
    label: str
    jobs: int

    @property
    def has_bar(self) -> bool:
        return self.state in ("queued", "running", "done", "stopped")

    @property
    def indeterminate(self) -> bool:
        """Running with no total yet: the bar shows motion, not a fraction."""
        return self.state == "running" and self.total is None

    @property
    def max(self) -> int:
        return self.total or 1

    @property
    def value(self) -> int:
        return self.max if self.state == "done" else min(self.done, self.max)

    @property
    def steps(self) -> str:
        """ "14 of 84 searches", or "" while the total is unknown."""
        if self.total is None:
            return ""
        one, many = _UNITS.get(self.key, _SEARCH)
        return f"{self.done} of {self.total} {one if self.total == 1 else many}"

    @property
    def aria_label(self) -> str:
        """What a screen reader says for the bar: "Workday career sites, 14 of 84 searches"."""
        if self.state == "queued":
            return f"{self.name}, waiting"
        return f"{self.name}, {self.steps or 'working'}"

    @property
    def jobs_text(self) -> str:
        return f"+{self.jobs} {'job' if self.jobs == 1 else 'jobs'}"


def source_bars(db_path: Any, run_id: int) -> tuple[SourceBar, ...]:
    return tuple(
        SourceBar(
            row.source,
            _NAMES.get(row.source, row.source),
            row.state,
            row.done,
            row.total,
            row.label,
            row.jobs,
        )
        for row in progress.for_run(db_path, run_id)
    )


@dataclass(frozen=True)
class Activity:
    # "" (nothing to show), "running", "idle", "done", "stopped" or "error".
    state: str = ""
    message: str = ""
    lines: tuple[str, ...] = ()
    link: tuple[str, str] | None = None
    # The run a Stop button would stop: set only while it can still be stopped.
    stop_run_id: int | None = None
    # Per-source progress bars, shown on the Jobs page only (`with_sources`).
    sources: tuple[SourceBar, ...] = ()
    with_sources: bool = False

    @property
    def running(self) -> bool:
        return self.state == "running"


def friendly_time(iso: str | None) -> str:
    """A stored UTC timestamp as local time: "today at 10:42" or "Dec 12 at 10:42"."""
    if not iso:
        return ""
    try:
        when = datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return iso
    clock = when.strftime("%H:%M")
    if when.date() == datetime.now().astimezone().date():
        return f"today at {clock}"
    return f"{when.strftime('%b')} {when.day} at {clock}"


_COSINE = re.compile(r"cosine_scored=(\d+)")
_RERANKED = re.compile(r"^reranked (\d+)/\d+")


def plain_summary(kind: str, summary: str | None) -> str:
    """A run's stored summary in plain words. Rank, rerank and tailor store
    operator detail (counts, costs, paths); the person gets just the gist."""
    text = summary or ""
    if kind == "rank" and (m := _COSINE.search(text)):
        return f"Scored {m.group(1)} jobs."
    if kind == "rerank" and (m := _RERANKED.match(text)):
        return f"Double-checked {m.group(1)} jobs."
    if kind == "tailor" and text.startswith("tailored"):
        return "Your tailored resume is on the job's page."
    return _sentence(text)


def _sentence(text: str | None) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _fetch_progress(db_path: Any, run_id: int | None, lines: list[runs.Line]) -> str:
    """ "3 of 7 sources done.": from the run's progress rows, else from its log."""
    rows = progress.for_run(db_path, run_id) if run_id is not None else []
    if rows:
        done = sum(1 for row in rows if row.state in progress.FINAL)
        return f"{done} of {len(rows)} sources done."
    total = next((m for ln in lines if (m := _SOURCES_TOTAL.match(ln.message))), None)
    if total is None:
        return ""
    done = sum(1 for ln in lines if _SOURCE_DONE.match(ln.message))
    return f"{done} of {total.group(1)} sources done."


def _claimed(app: Any, slug: str) -> list[str]:
    claims: set[tuple[str, str]] = getattr(app.state, "run_claims", set())
    return sorted(kind for s, kind in claims if s == slug and kind in RUNNING)


def build(
    app: Any, profile: Profile, *, was_running: bool = False, with_sources: bool = False
) -> Activity:
    """What the panel shows now. `was_running` says the last poll saw a run going.

    `with_sources` (the Jobs page) adds a fetch's per-source progress, while it
    runs and in the poll that sees it end; a later page load shows none."""
    panel, run = _panel(app, profile, was_running)
    if not with_sources:
        return panel
    bars = source_bars(profile.db_path, run.id) if run and run.kind == "fetch" else ()
    return replace(panel, sources=bars, with_sources=True)


def _panel(app: Any, profile: Profile, was_running: bool) -> tuple[Activity, runs.Run | None]:
    """The panel, and the run it is about while that run is going or just ended."""
    db = profile.db_path
    recent = runs.list_runs(db, limit=_RECENT)
    going = [r for r in recent if r.status == "running" and runs.active(db, r.kind)]
    log = (f"/p/{profile.slug}/logs", "View log")
    if going or _claimed(app, profile.slug):
        run = going[0] if going else None
        kind = run.kind if run else _claimed(app, profile.slug)[0]
        lines = runs.lines(db, run.id) if run else []
        message = f"{RUNNING.get(kind, kind)} for {profile.display_name}."
        if kind == "fetch":
            message = f"{message} {_fetch_progress(db, run.id if run else None, lines)}".strip()
        recent_lines = tuple(ln.message for ln in lines[-_RECENT:])
        if run and run.cancel_requested:
            return Activity("running", f"{message} Stopping…", recent_lines, log), run
        stop_id = run.id if run else None
        return Activity("running", message, recent_lines, log, stop_run_id=stop_id), run

    last = next((r for r in recent if r.status != "running"), None)
    if last is None:
        return Activity(), None
    summary = plain_summary(last.kind, last.summary)
    if was_running and last.status == "ok":
        jobs = (f"/p/{profile.slug}/", "See jobs")
        link = jobs if last.kind in ("fetch", "rank", "rerank") else log
        done = f"{DONE.get(last.kind, last.kind)}. {summary}".strip()
        return Activity("done", done, (), link), last
    if was_running and last.status == "cancelled":
        stopped = f"{STOPPED.get(last.kind, last.kind)}. {summary}".strip()
        return Activity("stopped", stopped, (), log), last
    if was_running:
        name = RUNNING.get(last.kind, last.kind)
        return Activity("error", f"{name} stopped with an error. {summary}".strip(), (), log), last
    when = friendly_time(last.finished_at or last.started_at)
    noun = LAST.get(last.kind, last.kind)
    if last.status == "ok":
        message = f"{noun}: {when}. {summary}".strip()
    elif last.status == "cancelled":
        message = f"{noun}: stopped {when}. {summary}".strip()
    else:
        message = f"{noun} did not finish ({last.status}), {when}."
    return Activity("idle", message, (), log), None
