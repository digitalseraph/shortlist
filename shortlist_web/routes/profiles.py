"""Profile creation, switching and deletion. These routes are not profile-scoped."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from shortlist import profiles, state
from shortlist_web.routes._shared import get_env

router = APIRouter()


def _new_form(request: Request, *, error: str = "", code: int = 200, **values: str) -> HTMLResponse:
    """The Add a person form, re-filled with `values` when showing an error."""
    html = (
        get_env(request)
        .get_template("profiles_new.html")
        .render(request=request, error=error, **values)
    )
    return HTMLResponse(html, status_code=code)


def _people(request: Request, *, error: str = "", code: int = 200) -> HTMLResponse:
    html = (
        get_env(request)
        .get_template("profiles_list.html")
        .render(request=request, profiles=profiles.list_profiles(), error=error)
    )
    return HTMLResponse(html, status_code=code)


@router.get("/profiles/new", response_class=HTMLResponse)
def new_profile_form(request: Request) -> HTMLResponse:
    return _new_form(request)


@router.get("/profiles", response_class=HTMLResponse)
def list_profiles_view(request: Request) -> HTMLResponse:
    return _people(request)


@router.post("/profiles", response_class=HTMLResponse, response_model=None)
def create_profile(
    request: Request, slug: str = Form(...), display_name: str = Form(...)
) -> Response:
    # A whitespace-only name would pass HTML `required` and Form(...), then
    # store unequal to its own `.strip()`-ed confirmation at delete time,
    # making the profile permanently undeletable through the UI. Reject it
    # here, before create() writes anything, and store the trimmed form.
    name = display_name.strip()
    error = "" if name else "display name cannot be blank"
    if not error:
        try:
            prof = profiles.create(slug, name)
        except profiles.ProfileError as exc:
            error = str(exc)
    if error:
        return _new_form(request, error=error, code=400, slug=slug, display_name=display_name)
    state.set_last_profile(prof.slug)
    return RedirectResponse(f"/p/{prof.slug}/", status_code=303)


@router.post("/profiles/{slug}/delete", response_class=HTMLResponse, response_model=None)
def delete_profile(request: Request, slug: str, confirm: str = Form(...)) -> Response:
    """Delete a profile. The typed display name is the confirmation."""
    try:
        prof = profiles.load(slug)
    except profiles.ProfileError as exc:
        # A malformed slug raises InvalidSlugError (via profile_dirs ->
        # validate_slug), not ProfileNotFoundError. Same rationale as
        # _shared.profile_dep: malformed and absent are both "no such
        # profile" to the caller, not a 500.
        return _people(request, error=str(exc), code=404)
    if confirm.strip() != prof.display_name:
        return _people(request, error="type the display name exactly to confirm", code=400)
    profiles.delete(slug)
    return RedirectResponse("/profiles", status_code=303)
