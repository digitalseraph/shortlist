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
    "interrupted": ("Stopped", "setup"),
    "running": ("Running", "running"),
}


@dataclass(frozen=True)
class LogLine:
    clock: str  # local time of day
    level: str
    message: str


@dataclass(frozen=True)
class LogRun:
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


def _row(db: Path, run: runs.Run) -> LogRun:
    status, tone = STATUSES.get(run.status, (run.status.capitalize(), "off"))
    lines = tuple(LogLine(_clock(ln.at), ln.level, ln.message) for ln in runs.lines(db, run.id))
    return LogRun(
        kind=KINDS.get(run.kind, run.kind.capitalize()),
        status=status,
        tone=tone,
        when=friendly_time(run.started_at),
        summary=plain_summary(run.kind, run.summary),
        lines=lines,
    )


@router.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    history = [_row(profile.db_path, run) for run in runs.list_runs(profile.db_path)]
    html = (
        get_env(request)
        .get_template("logs.html")
        .render(**page_context(request, profile, history=history))
    )
    return HTMLResponse(html)
