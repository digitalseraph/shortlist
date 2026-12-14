"""Sources: every job source, what it targets, and per-person on/off + settings."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from shortlist.config import Prefs, load_prefs
from shortlist.profiles import Profile
from shortlist.sources import catalog
from shortlist.sources._ratelimit import clock
from shortlist.store import db as store_db
from shortlist.store import pauses
from shortlist_web import settings_forms
from shortlist_web.routes._shared import (
    current_prefs,
    get_env,
    page_context,
    profile_dep,
    saved_redirect,
    write_with_backup,
)

router = APIRouter()


def _render(
    request: Request,
    profile: Profile,
    *,
    prefs: Prefs | None,
    values: dict[str, object],
    error: str = "",
    note: str = "",
    code: int = 200,
) -> HTMLResponse:
    statuses = store_db.source_statuses(profile.db_path)
    paused = pauses.all_active_pauses(profile.db_path)
    cards = [
        _card(info, prefs, values, statuses.get(info.key), paused.get(info.key, []))
        for info in catalog.CATALOG
    ]
    groups = [
        (heading, lead, sorted(members, key=lambda c: c["state"] != "on"))
        for access, (heading, lead) in _GROUPS.items()
        if (members := [c for c in cards if c["info"].built and c["info"].access == access])
    ]
    later = [c for c in cards if not c["info"].built]
    html = (
        get_env(request)
        .get_template("sources.html")
        .render(
            **page_context(
                request,
                profile,
                groups=groups,
                later=later,
                values=values,
                error=error,
                note=note,
            )
        )
    )
    return HTMLResponse(html, status_code=code)


# Group headings by how a source is reached, in the words a job seeker uses.
_GROUPS: dict[str, tuple[str, str]] = {
    "Company ATS API": (
        "Employer career sites",
        "Every open job at the employers you list, read from their own careers site.",
    ),
    "Job search API": ("Job search sites", "Searches big job sites for the words you give."),
    "Feed": ("Job feeds", "Lists that other sites publish, read as they come."),
    "Scraped": (
        "Public listings",
        "Job pages read like a visitor would. Slower, and sometimes blocked for a while.",
    ),
}


def _card(
    info: catalog.SourceInfo,
    prefs: Prefs | None,
    values: dict[str, object],
    status: store_db.SourceStatus | None,
    paused: list[pauses.Pause],
) -> dict[str, Any]:
    """One source's card: its switch, and a state of "on", "setup" or "off".

    "setup" is a source that is switched on but won't run, because a list it
    needs is empty or a key it needs isn't set. A ticked box alone isn't "on".
    """
    missing_env = [name for name in info.env if not os.environ.get(name)]
    if info.flag:
        switched_on = bool(values.get(info.flag))
    else:
        switched_on = info.key not in (prefs.disabled_sources if prefs else [])
    runs = bool(prefs) and catalog.is_enabled(prefs, info)  # type: ignore[arg-type]
    state, note = "off", ""
    if switched_on and runs and missing_env:
        state = "setup"
        note = "Needs a key that isn't set yet. Ask whoever set up Shortlist."
    elif switched_on and runs:
        state = "on"
    elif switched_on:
        state = "setup"
        empty = " and ".join(f.label for f in info.fields if not values.get(f.name)).lower()
        note = f"Add {empty or 'something to search'} so it has something to search."
    return {
        "info": info,
        "switched_on": switched_on,
        "state": state,
        "note": note,
        "status": status,
        "missing_env": missing_env,
        # Sites or the whole source left alone after rate limiting, until a local time.
        "pauses": [
            {"key": f"{p.source}|{p.target}", "name": p.label or p.target, "until": clock(p.until)}
            for p in paused
        ],
    }


@router.get("/sources", response_class=HTMLResponse)
def sources_view(
    request: Request, profile: Profile = Depends(profile_dep), saved: bool = False
) -> HTMLResponse:
    return _page(request, profile, note="Saved." if saved else "")


@router.post("/sources/resume", response_class=HTMLResponse)
async def resume_target(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    """Try now: end one rate-limit pause so the next search tries that target."""
    source, _, target = str((await request.form()).get("pause") or "").partition("|")
    paused = pauses.active_pauses(profile.db_path, source).get(target)
    if paused is None:
        return _page(request, profile, error="That pause has already ended.", code=400)
    pauses.clear_pause(profile.db_path, source, target)
    name = paused.label or paused.target or catalog.get(source).label
    return _page(request, profile, note=f"{name} will be tried on the next search.")


def _page(
    request: Request, profile: Profile, *, note: str = "", error: str = "", code: int = 200
) -> HTMLResponse:
    try:
        prefs: Prefs | None = load_prefs(profile.prefs_path)
    except Exception as exc:  # noqa: BLE001 - yaml and pydantic raise unrelated types
        return _render(
            request,
            profile,
            prefs=None,
            values={},
            error=f"prefs.yaml could not be loaded ({exc}); fix it under Settings > Advanced.",
        )
    values = settings_forms.prefs_values(prefs) if prefs else {}
    return _render(request, profile, prefs=prefs, values=values, note=note, error=error, code=code)


@router.post("/sources", response_class=HTMLResponse, response_model=None)
async def save_sources(
    request: Request, profile: Profile = Depends(profile_dep)
) -> HTMLResponse | RedirectResponse:
    form = await request.form()
    data = settings_forms.sources_data(form, current_prefs(profile))
    try:
        prefs = Prefs.model_validate(data)
    except ValidationError as exc:
        return _render(request, profile, prefs=None, values=data, error=str(exc), code=400)
    write_with_backup(
        profile.prefs_path, settings_forms.to_yaml(settings_forms.PREFS_HEADER, prefs)
    )
    return saved_redirect(profile, form.get("next"), f"/p/{profile.slug}/sources?saved=1")
