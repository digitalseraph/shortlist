"""The help page: what each part of Shortlist does, in plain words."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from shortlist.profiles import Profile
from shortlist.store import db as store_db
from shortlist_web import tours
from shortlist_web.routes._shared import get_env, page_context, profile_dep

router = APIRouter()


def _walkthroughs(profile: Profile, is_admin: bool) -> list[tuple[tours.Tour, str | None]]:
    """Each walkthrough with the page it starts on. A job's page uses the top job, if any."""
    base = f"/p/{profile.slug}"
    top = store_db.list_jobs(profile.db_path, limit=1)
    job_href = f"{base}/job/{top[0].id}" if top else None
    return [
        (tour, job_href if tour.key == "job" else tours.page_href(tour, base))
        for tour in tours.TOURS.values()
        if is_admin or tour.key not in tours.ADMIN_ONLY
    ]


@router.get("/help", response_class=HTMLResponse)
def help_page(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    ctx = page_context(request, profile)
    ctx["walkthroughs"] = _walkthroughs(profile, bool(ctx["is_admin"]))
    html = get_env(request).get_template("help.html").render(**ctx)
    return HTMLResponse(html)
