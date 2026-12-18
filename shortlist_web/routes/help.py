"""The help page: what each part of Shortlist does, in plain words."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from shortlist.profiles import Profile
from shortlist_web.routes._shared import get_env, page_context, profile_dep

router = APIRouter()


@router.get("/help", response_class=HTMLResponse)
def help_page(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    html = get_env(request).get_template("help.html").render(**page_context(request, profile))
    return HTMLResponse(html)
