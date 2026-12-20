"""Profile creation, switching and deletion. These routes are not profile-scoped."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from starlette.responses import Response

from shortlist import accounts, places, profiles, state
from shortlist_web.routes._shared import get_env, page_context

router = APIRouter()


@dataclass(frozen=True)
class NewPerson:
    """What the Add a person form sent, kept as typed so an error can re-fill it."""

    display_name: str = ""
    slug: str = ""
    titles: str = ""
    place: str = ""
    remote_ok: bool = False
    comp_floor_usd: str = ""


def slugify(name: str) -> str:
    """A web address name from a display name: "Zoë Martin" becomes "zoe-martin"."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:32].rstrip("-")


def _shell(request: Request, **extra: object) -> dict[str, object]:
    """The app shell for the People pages, when someone is active.

    With nobody to show (first run, or several people and none picked yet),
    the pages render without the sidebar.
    """
    try:
        active = profiles.resolve()
    except profiles.ProfileError:
        return {"request": request}
    return page_context(request, active, section="people", **extra)


def _new_form(
    request: Request,
    form: NewPerson | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """The Add a person form, re-filled from `form` when showing `errors`."""
    html = (
        get_env(request)
        .get_template("profiles_new.html")
        .render(
            **_shell(request, tour=""),  # the People walkthrough is for the list
            errors=errors or {},
            has_people=bool(profiles.list_profiles()),
            **asdict(form or NewPerson()),
        )
    )
    return HTMLResponse(html, status_code=400 if errors else 200)


def _people(request: Request, *, error: str = "", code: int = 200) -> HTMLResponse:
    html = (
        get_env(request)
        .get_template("profiles_list.html")
        .render(**_shell(request), profiles=profiles.list_profiles(), error=error)
    )
    return HTMLResponse(html, status_code=code)


def _prefs_overrides(form: NewPerson) -> tuple[dict[str, object], dict[str, str]]:
    """The person's starting prefs from the form, or the errors to show instead.

    Replaces the seed's titles, places and pay floor, and turns the seed's
    seniority words off: "senior" and "staff" fit engineers, not most people.
    """
    errors: dict[str, str] = {}
    titles = [line.strip() for line in form.titles.splitlines() if line.strip()]
    if not titles:
        errors["titles"] = "Add at least one job title."
    place = places.canonical(form.place) if form.place.strip() else ""
    if place is None:
        errors["place"] = "That place isn't one we know. Pick one of the suggestions, or Remote."
    floor = form.comp_floor_usd.replace(",", "").replace("$", "").strip()
    if floor and not floor.isdigit():
        errors["comp_floor_usd"] = "Enter yearly pay in dollars, like 55000, or leave it empty."
    overrides: dict[str, object] = {
        "titles": titles,
        "seniority": [],
        # `locations` keeps jobs by their location text; Remote is the remote_ok switch.
        "locations": [place] if place and place != places.REMOTE else [],
        "search_locations": [place] if place else [],
        "remote_ok": form.remote_ok or place == places.REMOTE,
        "comp_floor_usd": int(floor) if floor.isdigit() else 0,
    }
    return overrides, errors


@router.get("/profiles/new", response_class=HTMLResponse)
def new_profile_form(request: Request) -> HTMLResponse:
    return _new_form(request)


@router.get("/profiles", response_class=HTMLResponse)
def list_profiles_view(request: Request) -> HTMLResponse:
    return _people(request)


@router.post("/profiles", response_class=HTMLResponse, response_model=None)
def create_profile(
    request: Request,
    display_name: str = Form(""),
    slug: str = Form(""),
    titles: str = Form(""),
    place: str = Form(""),
    remote_ok: bool = Form(False),
    comp_floor_usd: str = Form(""),
) -> Response:
    form = NewPerson(display_name, slug.strip(), titles, place, remote_ok, comp_floor_usd)
    # A whitespace-only name would pass HTML `required`, then store unequal
    # to its own `.strip()`-ed confirmation at delete time, making the
    # profile permanently undeletable through the UI. Reject it here, before
    # create() writes anything, and store the trimmed form.
    name = display_name.strip()
    overrides, errors = _prefs_overrides(form)
    if not name:
        errors = {"display_name": "Name cannot be blank.", **errors}
    web_name = form.slug or slugify(name)
    if name and not web_name:
        errors["slug"] = "Choose a web address name: lowercase letters, numbers and dashes."
    if errors:
        return _new_form(request, form, errors)
    try:
        prof = profiles.create(web_name, name, prefs_overrides=overrides)
    except profiles.ProfileError as exc:
        return _new_form(request, form, {"slug": str(exc)})
    except ValidationError as exc:
        return _new_form(request, form, {"_form": str(exc)})
    state.set_last_profile(prof.slug)
    return RedirectResponse(f"/p/{prof.slug}/start", status_code=303)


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
    # Their logins would otherwise point at nobody.
    accounts.remove_for_profile(slug)
    return RedirectResponse("/profiles", status_code=303)
