"""The activity panel: what is running for a person, or what last ran.

Built from the `task_runs` table, which every process (web, TUI, CLI) writes,
plus this process's run claims, which cover the moment between a button
press and the background task writing its run row.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from shortlist.profiles import Profile
from shortlist.store import runs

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


@dataclass(frozen=True)
class Activity:
    # "" (nothing to show), "running", "idle", "done", "stopped" or "error".
    state: str = ""
    message: str = ""
    lines: tuple[str, ...] = ()
    link: tuple[str, str] | None = None
    # The run a Stop button would stop: set only while it can still be stopped.
    stop_run_id: int | None = None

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


def _fetch_progress(lines: list[runs.Line]) -> str:
    total = next((m for ln in lines if (m := _SOURCES_TOTAL.match(ln.message))), None)
    if total is None:
        return ""
    done = sum(1 for ln in lines if _SOURCE_DONE.match(ln.message))
    return f"{done} of {total.group(1)} sources done."


def _claimed(app: Any, slug: str) -> list[str]:
    claims: set[tuple[str, str]] = getattr(app.state, "run_claims", set())
    return sorted(kind for s, kind in claims if s == slug and kind in RUNNING)


def build(app: Any, profile: Profile, *, was_running: bool = False) -> Activity:
    """What the panel shows now. `was_running` says the last poll saw a run going."""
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
            message = f"{message} {_fetch_progress(lines)}".strip()
        recent_lines = tuple(ln.message for ln in lines[-_RECENT:])
        if run and run.cancel_requested:
            return Activity("running", f"{message} Stopping…", recent_lines, log)
        stop_id = run.id if run else None
        return Activity("running", message, recent_lines, log, stop_run_id=stop_id)

    last = next((r for r in recent if r.status != "running"), None)
    if last is None:
        return Activity()
    summary = plain_summary(last.kind, last.summary)
    if was_running and last.status == "ok":
        jobs = (f"/p/{profile.slug}/", "See jobs")
        link = jobs if last.kind in ("fetch", "rank", "rerank") else log
        return Activity("done", f"{DONE.get(last.kind, last.kind)}. {summary}".strip(), (), link)
    if was_running and last.status == "cancelled":
        return Activity(
            "stopped", f"{STOPPED.get(last.kind, last.kind)}. {summary}".strip(), (), log
        )
    if was_running:
        name = RUNNING.get(last.kind, last.kind)
        return Activity("error", f"{name} stopped with an error. {summary}".strip(), (), log)
    when = friendly_time(last.finished_at or last.started_at)
    noun = LAST.get(last.kind, last.kind)
    if last.status == "ok":
        message = f"{noun}: {when}. {summary}".strip()
    elif last.status == "cancelled":
        message = f"{noun}: stopped {when}. {summary}".strip()
    else:
        message = f"{noun} did not finish ({last.status}), {when}."
    return Activity("idle", message, (), log)
