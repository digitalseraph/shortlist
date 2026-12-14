"""Saved history of fetch / rank / tailor runs for one person."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from shortlist.profiles import Profile
from shortlist.store import runs
from shortlist_web.activity import friendly_time, plain_summary
from shortlist_web.routes._shared import get_env, page_context, profile_dep

router = APIRouter()

# Run kinds and statuses in plain words, with the badge tone for each status.
KINDS = {
    "fetch": "Job search",
    "rank": "Scoring",
    "rerank": "AI double-check",
    "tailor": "Tailoring",
}
STATUSES = {
    "ok": ("Done", "on"),
    "error": ("Failed", "error"),
    "cancelled": ("Stopped", "off"),  # someone pressed Stop (or Ctrl+C)
    "interrupted": ("Interrupted", "setup"),  # its process died mid-run
    "running": ("Running", "running"),
}
STOPPING = ("Stopping", "running")


@dataclass(frozen=True)
class LogLine:
    clock: str  # local time of day
    level: str
    message: str


@dataclass(frozen=True)
class LogRun:
    id: int
    can_stop: bool
    kind: str
    status: str
    tone: str
    when: str
    summary: str
    lines: tuple[LogLine, ...]


def _clock(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%H:%M:%S")
    except ValueError:
        return iso


def _row(db: Path, run: runs.Run, going: set[int]) -> LogRun:
    status, tone = STATUSES.get(run.status, (run.status.capitalize(), "off"))
    stopping = run.status == "running" and run.cancel_requested
    if stopping:
        status, tone = STOPPING
    lines = tuple(LogLine(_clock(ln.at), ln.level, ln.message) for ln in runs.lines(db, run.id))
    return LogRun(
        id=run.id,
        can_stop=run.id in going and not stopping,
        kind=KINDS.get(run.kind, run.kind.capitalize()),
        status=status,
        tone=tone,
        when=friendly_time(run.started_at),
        summary=plain_summary(run.kind, run.summary),
        lines=lines,
    )


@router.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    db = profile.db_path
    recent = runs.list_runs(db)
    # Only a run still showing signs of life can be stopped; a stale "running"
    # row belongs to a process that died.
    kinds = {run.kind for run in recent if run.status == "running"}
    going = {active.id for kind in kinds if (active := runs.active(db, kind))}
    history = [_row(db, run, going) for run in recent]
    html = (
        get_env(request)
        .get_template("logs.html")
        .render(**page_context(request, profile, history=history))
    )
    return HTMLResponse(html)
