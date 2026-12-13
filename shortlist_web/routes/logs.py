"""Saved history of fetch / rank / tailor runs for one person."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from shortlist.profiles import Profile
from shortlist.store import runs
from shortlist_web.routes._shared import get_env, page_context, profile_dep

router = APIRouter()


@router.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    db = profile.db_path
    history = [(run, runs.lines(db, run.id)) for run in runs.list_runs(db)]
    html = (
        get_env(request)
        .get_template("logs.html")
        .render(**page_context(request, profile, history=history))
    )
    return HTMLResponse(html)
