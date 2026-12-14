"""Applications kanban route."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from shortlist.profiles import Profile
from shortlist.tracker.state import InvalidStatusTransitionError, allowed_next
from shortlist_tui.data import list_job_rows
from shortlist_web.routes._shared import (
    apply_status,
    get_env,
    in_status_order,
    page_context,
    profile_dep,
    toast,
)

router = APIRouter()

_COLUMNS = ("tailored", "applied", "screen", "interview", "offer", "rejected")


def _allowed_graph() -> dict[str, list[str]]:
    """Status → allowed next statuses, JSON-serializable for the kanban client."""
    sources = (*_COLUMNS, "new")
    return {s: in_status_order(allowed_next(s)) for s in sources}  # type: ignore[arg-type]


def _render(
    request: Request, profile: Profile, *, error: str = "", code: int = 200
) -> HTMLResponse:
    by_status = {s: list_job_rows(profile.db_path, status=s) for s in _COLUMNS}  # type: ignore[arg-type]
    html = (
        get_env(request)
        .get_template("applications.html")
        .render(
            **page_context(
                request,
                profile,
                columns=_COLUMNS,
                by_status=by_status,
                allowed=_allowed_graph(),
                error=error,
            )
        )
    )
    return HTMLResponse(html, status_code=code)


@router.get("/applications", response_class=HTMLResponse)
def applications(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    return _render(request, profile)


@router.post(
    "/applications/move/{job_id}",
    response_class=HTMLResponse,
    response_model=None,
)
def move_application(
    request: Request,
    job_id: int,
    status: str = Form(""),
    back: str = Form(""),
    profile: Profile = Depends(profile_dep),
) -> HTMLResponse | RedirectResponse:
    """Move a card: validate the transition and persist it.

    Drag and the scripted "Move to" form get a toast back. The plain form
    (no JavaScript) sends `back=1` and gets the board again: redirected
    after a move, re-rendered with the error after a refused one.

    A job id that is not in this profile's database is just as much "not
    found" as one that never existed, so it 404s rather than 500ing —
    ``transition_status`` raises a plain ValueError for a missing row, and
    InvalidStatusTransitionError (a ValueError subclass) for a disallowed
    one, so the more specific case is caught first.
    """
    try:
        if not status:
            raise InvalidStatusTransitionError("Pick a column to move the job to.")
        apply_status(profile.db_path, job_id, status)
    except ValueError as e:
        code = 400 if isinstance(e, InvalidStatusTransitionError) else 404
        if back:
            return _render(request, profile, error=str(e), code=code)
        return toast(request, str(e), "error", code=code)
    if back:
        return RedirectResponse(f"/p/{profile.slug}/applications", status_code=303)
    return toast(request, f"Moved to {status.capitalize()}.", "info")
