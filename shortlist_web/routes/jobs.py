"""Job listing, detail, and status tracking routes."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from shortlist.config import Prefs, load_prefs
from shortlist.profiles import Profile
from shortlist.store import db as store_db
from shortlist.tracker.state import InvalidStatusTransitionError, allowed_next
from shortlist_tui.data import JobRow, list_job_rows
from shortlist_web.routes._shared import apply_status, get_env, page_context, profile_dep, toast

router = APIRouter()


def _load_tailor_dir(db_path: Path, job_id: int) -> Path | None:
    """Return the tailor output directory for a job, or None if not recorded."""
    with store_db.connect(db_path) as conn:
        row = conn.execute(
            "SELECT output_dir FROM tailor_outputs WHERE job_id = ?", (job_id,)
        ).fetchone()
    if row is None:
        return None
    return Path(row[0])


# A key returning None means "no value" (unranked, no posted date): those
# rows go last in either direction.
_SORT_KEYS: dict[str, Callable[[JobRow], Any]] = {
    "score": lambda r: r.score,
    "company": lambda r: r.company.lower(),
    "title": lambda r: r.title.lower(),
    "location": lambda r: (r.location or "").lower(),
    "comp": lambda r: r.comp_max or r.comp_min or 0,
    "status": lambda r: r.status,
    "posted": lambda r: r.posted_at,
}


def _sort_rows(rows: list[JobRow], sort: str, direction: str) -> list[JobRow]:
    key_fn = _SORT_KEYS.get(sort, _SORT_KEYS["score"])
    have = [r for r in rows if key_fn(r) is not None]
    missing = [r for r in rows if key_fn(r) is None]
    return sorted(have, key=key_fn, reverse=direction == "desc") + missing


_MAX_AGE_CHOICES = (7, 30, 90, 365, 0)  # 0 = "all"


def _prefs_or_none(profile: Profile) -> Prefs | None:
    """The person's prefs, or None (show everything) if prefs.yaml won't load."""
    try:
        return load_prefs(profile.prefs_path)
    except (OSError, ValueError, yaml.YAMLError):  # ValidationError is a ValueError
        return None


@router.get("/", response_class=HTMLResponse)
def job_list(
    request: Request,
    profile: Profile = Depends(profile_dep),
    q: str | None = None,
    min_score: int = 0,
    max_age_days: int = 365,
    remote_only: bool = False,
    show_unfit: bool = False,
    sort: str = "score",
    dir: str = "desc",  # noqa: A002 — matches HTMX query name
) -> HTMLResponse:
    if sort not in _SORT_KEYS:
        sort = "score"
    if dir not in ("asc", "desc"):
        dir = "desc"
    if max_age_days not in _MAX_AGE_CHOICES:
        max_age_days = 365
    rows = list_job_rows(
        profile.db_path,
        min_score=min_score if min_score else None,
        max_age_days=max_age_days if max_age_days else None,
        prefs=_prefs_or_none(profile),
    )
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in r.company.lower() or ql in r.title.lower()]
    if remote_only:
        rows = [r for r in rows if r.remote]
    # Jobs that fail the person's prefs stay stored (a prefs change can
    # bring them back) but are hidden unless asked for.
    unfit_count = sum(not r.fits for r in rows)
    if not show_unfit:
        rows = [r for r in rows if r.fits]
    rows = _sort_rows(rows, sort, dir)
    ctx = page_context(
        request,
        profile,
        rows=rows,
        q=q or "",
        min_score=min_score,
        max_age_days=max_age_days,
        max_age_choices=_MAX_AGE_CHOICES,
        remote_only=remote_only,
        show_unfit=show_unfit,
        unfit_count=unfit_count,
        sort=sort,
        dir=dir,
    )
    # HTMX swaps target #joblist-wrap (sort clicks) or #job-tbody (filter inputs).
    # Filter inputs use hx-target="#job-tbody" and request just rows; sort
    # links target the wrap and request the full table.
    htmx_target = request.headers.get("HX-Target", "")
    if htmx_target == "job-tbody":
        template = "_joblist_rows.html"
    elif request.headers.get("HX-Request"):
        template = "_joblist_table.html"
    else:
        template = "job_list.html"
    html = get_env(request).get_template(template).render(**ctx)
    return HTMLResponse(html)


@router.get("/job/{job_id}", response_class=HTMLResponse)
def job_detail(
    request: Request, job_id: int, profile: Profile = Depends(profile_dep)
) -> HTMLResponse:
    jobs = [j for j in store_db.list_jobs(profile.db_path) if j.id == job_id]
    if not jobs:
        raise HTTPException(404, "job not found")
    job = jobs[0]
    out_dir = _load_tailor_dir(profile.db_path, job_id)
    materials: dict[str, str | None] = {}
    if out_dir and out_dir.exists():
        for stem in ("resume", "cover", "notes"):
            f = out_dir / f"{stem}.md"
            materials[stem] = f.read_text() if f.exists() else None
    html = (
        get_env(request)
        .get_template("job_detail.html")
        .render(
            **page_context(
                request,
                profile,
                job=job,
                materials=materials,
                allowed_next=sorted(allowed_next(job.status)),
            )
        )
    )
    return HTMLResponse(html)


@router.post("/track/{job_id}", response_class=HTMLResponse, response_model=None)
def track_status(
    request: Request,
    job_id: int,
    status: str = Form(...),
    profile: Profile = Depends(profile_dep),
) -> Response:
    try:
        apply_status(profile.db_path, job_id, status)
    except InvalidStatusTransitionError as e:
        return toast(request, str(e), "error", code=400)
    except ValueError as e:
        return toast(request, str(e), "error", code=404)
    return RedirectResponse(f"/p/{profile.slug}/job/{job_id}", status_code=303)
