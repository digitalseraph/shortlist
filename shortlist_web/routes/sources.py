"""Sources: every job source, what it targets, and per-person on/off + settings."""

from __future__ import annotations

import os
from typing import cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from shortlist.config import Prefs, load_prefs
from shortlist.profiles import Profile
from shortlist.sources import catalog
from shortlist.store import db as store_db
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
    cards = [
        {
            "info": info,
            "on": bool(prefs) and catalog.is_enabled(prefs, info),  # type: ignore[arg-type]
            "switched_on": info.key not in (prefs.disabled_sources if prefs else []),
            "status": statuses.get(info.key),
            "missing_env": [name for name in info.env if not os.environ.get(name)],
        }
        for info in catalog.CATALOG
    ]
    # Running sources first, then the rest, then the ones not built yet.
    cards.sort(key=lambda c: (not cast(catalog.SourceInfo, c["info"]).built, not c["on"]))
    html = (
        get_env(request)
        .get_template("sources.html")
        .render(
            **page_context(request, profile, cards=cards, values=values, error=error, note=note)
        )
    )
    return HTMLResponse(html, status_code=code)


@router.get("/sources", response_class=HTMLResponse)
def sources_view(
    request: Request, profile: Profile = Depends(profile_dep), saved: bool = False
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
    return _render(request, profile, prefs=prefs, values=values, note="Saved." if saved else "")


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
