"""The getting-started checklist page, and hiding or showing it again."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from shortlist import profiles
from shortlist.profiles import Profile
from shortlist_web.routes._shared import get_env, page_context, profile_dep

router = APIRouter()


@router.get("/start", response_class=HTMLResponse)
def getting_started(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    html = (
        get_env(request)
        .get_template("getting_started.html")
        .render(**page_context(request, profile))
    )
    return HTMLResponse(html)


def _set_dismissed(profile: Profile, dismissed: bool) -> None:
    # Absent rather than false when shown, so profile.yaml stays as it was.
    profiles.update_meta(profile, {"getting_started_dismissed": True if dismissed else None})


@router.post("/start/dismiss")
def dismiss(profile: Profile = Depends(profile_dep)) -> RedirectResponse:
    _set_dismissed(profile, True)
    return RedirectResponse(f"/p/{profile.slug}/", status_code=303)


@router.post("/start/restore")
def restore(profile: Profile = Depends(profile_dep)) -> RedirectResponse:
    _set_dismissed(profile, False)
    return RedirectResponse(f"/p/{profile.slug}/start", status_code=303)
