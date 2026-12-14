"""Job listing, detail, and status tracking routes."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.responses import Response

from shortlist import budget, paths
from shortlist.config import load_config
from shortlist.job_flags import job_flags
from shortlist.models import Job
from shortlist.profiles import Profile
from shortlist.ranker.hard_filter import passes
from shortlist.store import db as store_db
from shortlist.store import runs
from shortlist.study import is_stale, load_study_list, run_study
from shortlist.tracker.state import InvalidStatusTransitionError, allowed_next
from shortlist_tui.data import JobRow, list_job_rows
from shortlist_tui.data import _format_comp as format_comp
from shortlist_web.routes._shared import (
    DEFAULT_MAX_AGE,
    apply_status,
    get_env,
    in_status_order,
    page_context,
    prefs_or_none,
    profile_dep,
    safe_description,
)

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


def _int_or(raw: str, default: int) -> int:
    """A whole number from a query string, or `default` when blank or not a number."""
    try:
        return int(raw.strip())
    except ValueError:
        return default


@router.get("/", response_class=HTMLResponse)
def job_list(
    request: Request,
    profile: Profile = Depends(profile_dep),
    q: str | None = None,
    # Strings, not ints: an empty "Lowest match" box sends min_score= and an
    # int parameter would answer 422 instead of the list.
    min_score_raw: str = Query("", alias="min_score"),
    max_age_raw: str = Query("", alias="max_age_days"),
    remote_only: bool = False,
    show_unfit: bool = False,
    sort: str = "score",
    dir: str = "desc",  # noqa: A002 — matches HTMX query name
) -> HTMLResponse:
    if sort not in _SORT_KEYS:
        sort = "score"
    if dir not in ("asc", "desc"):
        dir = "desc"
    min_score = max(0, min(_int_or(min_score_raw, 0), 100))
    max_age_days = _int_or(max_age_raw, DEFAULT_MAX_AGE)
    if max_age_days not in _MAX_AGE_CHOICES:
        max_age_days = DEFAULT_MAX_AGE
    rows = list_job_rows(
        profile.db_path,
        min_score=min_score if min_score else None,
        max_age_days=max_age_days if max_age_days else None,
        prefs=prefs_or_none(profile),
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
        filtered=bool(q or min_score or remote_only or max_age_days != DEFAULT_MAX_AGE),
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
    return _render_detail(request, profile, job_id)


# Files a tailored job's folder may hold that the page offers as downloads.
# A fixed allowlist: the route never builds a path from anything else.
TAILOR_FILES = {
    "resume.pdf": "Resume (PDF)",
    "resume.docx": "Resume (Word)",
    "cover.pdf": "Cover letter (PDF)",
    "cover.docx": "Cover letter (Word)",
    "resume.md": "Resume (text)",
    "cover.md": "Cover letter (text)",
}


def _get_job(profile: Profile, job_id: int) -> Job:
    job = next((j for j in store_db.list_jobs(profile.db_path) if j.id == job_id), None)
    if job is None:
        raise HTTPException(404, "job not found")
    return job


def _tailor_run(app: Any, profile: Profile, job_id: int) -> tuple[bool, str]:
    """(running, last error) for tailoring this job.

    A tailor run's first line names its job ("tailor: job 12"). A claim
    with no run row yet is the moment between the button press and the
    background task starting, which can only be the job just asked for.
    """
    db, first = profile.db_path, f"tailor: job {job_id}"
    run = runs.active(db, "tailor")
    if run is not None:
        lines = runs.lines(db, run.id)
        return bool(lines) and lines[0].message == first, ""
    if (profile.slug, "tailor") in getattr(app.state, "run_claims", set()):
        return True, ""
    last = next((r for r in runs.list_runs(db, limit=10) if r.kind == "tailor"), None)
    if last is not None and last.status == "error":
        lines = runs.lines(db, last.id)
        if lines and lines[0].message == first:
            return False, last.summary or "unknown error"
    return False, ""


def _tailor_blocker(profile: Profile) -> str:
    """Why this person can't start tailoring now, in plain words, or ""."""
    if not profile.resume_path.exists():
        return "Add your resume first. Tailoring rewrites it for this job."
    not_connected = "AI isn't connected yet. Whoever set up Shortlist can connect it."
    cfg_path = paths.config_path()
    if not cfg_path.exists():
        return not_connected
    try:
        cfg = load_config(cfg_path)
    except (OSError, ValueError, yaml.YAMLError):
        return "The shared settings file can't be read. Whoever set up Shortlist can fix it."
    if not os.environ.get(cfg.anthropic.key_env_var):
        return not_connected
    return budget.over_budget(cfg.budget) or ""


def _materials_context(request: Request, profile: Profile, job_id: int) -> dict[str, object]:
    """What the tailored-materials section shows: progress, results or the button."""
    out_dir = _load_tailor_dir(profile.db_path, job_id)
    materials: dict[str, str] = {}
    files: list[tuple[str, str]] = []
    if out_dir and out_dir.exists():
        for stem in ("resume", "cover", "notes"):
            f = out_dir / f"{stem}.md"
            if f.exists():
                materials[stem] = f.read_text()
        files = [(name, label) for name, label in TAILOR_FILES.items() if (out_dir / name).exists()]
    running, failed = _tailor_run(request.app, profile, job_id)
    return {
        "materials": materials,
        "files": files,
        "tailoring": running,
        "tailor_error": failed,
        "tailor_blocker": "" if materials or running else _tailor_blocker(profile),
    }


def _render_detail(
    request: Request, profile: Profile, job_id: int, *, error: str = "", code: int = 200
) -> HTMLResponse:
    job = _get_job(profile, job_id)
    prefs = prefs_or_none(profile)
    html = (
        get_env(request)
        .get_template("job_detail.html")
        .render(
            **page_context(
                request,
                profile,
                job=job,
                description_html=safe_description(job.description_md),
                flags=job_flags(job),
                fits=prefs is None or passes(job, prefs),
                pay=format_comp(job.comp_min, job.comp_max).replace("—", ""),
                allowed_next=in_status_order(allowed_next(job.status)),
                back_href=_back_to_jobs(request, profile),
                error=error,
                **_materials_context(request, profile, job_id),
                **_study_context(profile, job_id),
            )
        )
    )
    return HTMLResponse(html, status_code=code)


def _back_to_jobs(request: Request, profile: Profile) -> str:
    """The jobs list the person came from, filters and all, or the plain list.

    Only this person's own list on this host is trusted from the Referer.
    """
    plain = f"/p/{profile.slug}/"
    ref = urlsplit(request.headers.get("referer", ""))
    if ref.netloc != request.url.netloc or ref.path != plain:
        return plain
    return f"{plain}?{ref.query}" if ref.query else plain


@router.get("/job/{job_id}/materials", response_class=HTMLResponse)
def job_materials(
    request: Request, job_id: int, profile: Profile = Depends(profile_dep)
) -> HTMLResponse:
    """The tailored-materials section alone, polled while tailoring runs."""
    job = _get_job(profile, job_id)
    ctx = page_context(request, profile, job=job, **_materials_context(request, profile, job_id))
    return HTMLResponse(get_env(request).get_template("_materials.html").render(**ctx))


@router.get("/job/{job_id}/file/{name}")
def job_file(job_id: int, name: str, profile: Profile = Depends(profile_dep)) -> FileResponse:
    """Download one of a tailored job's files. Only allowlisted names are served."""
    if name not in TAILOR_FILES:
        raise HTTPException(404, "no such file")
    out_dir = _load_tailor_dir(profile.db_path, job_id)
    path = out_dir / name if out_dir else None
    if path is None or not path.is_file():
        raise HTTPException(404, "no such file")
    company = _get_job(profile, job_id).company
    return FileResponse(path, filename=f"{profile.slug}-{_slugify(company)}-{name}")


def _slugify(text: str) -> str:
    return "-".join("".join(c if c.isalnum() else " " for c in text.lower()).split())[:40]


def _study_context(profile: Profile, job_id: int) -> dict[str, object]:
    study = load_study_list(profile.db_path, job_id)
    stale = study is not None and is_stale(study, profile.resume_path)
    return {"study": study, "study_stale": stale}


def _study_blocker(profile: Profile) -> str | None:
    """Why a study list can't be made right now, or None."""
    if not paths.config_path().exists():
        return "config.yaml not found. Create it from Settings first."
    if not profile.resume_path.exists():
        return f"resume not found at {profile.resume_path}"
    cfg = load_config(paths.config_path())
    if not os.environ.get(cfg.anthropic.key_env_var):
        return f"{cfg.anthropic.key_env_var} not set"
    return budget.over_budget(cfg.budget)


@router.post("/job/{job_id}/study", response_class=HTMLResponse)
def make_study(
    request: Request, job_id: int, profile: Profile = Depends(profile_dep)
) -> HTMLResponse:
    """Make (or redo) the job's study list and return the refreshed section."""
    job = next((j for j in store_db.list_jobs(profile.db_path) if j.id == job_id), None)
    if job is None:
        raise HTTPException(404, "job not found")
    error = _study_blocker(profile)
    code = 400 if error else 200
    if error is None:
        from anthropic import Anthropic

        cfg = load_config(paths.config_path())
        try:
            run_study(
                profile.db_path,
                job_id,
                resume_path=profile.resume_path,
                client=Anthropic(api_key=os.environ[cfg.anthropic.key_env_var]),
                model=cfg.ranker.rerank_model,
            )
        except Exception as exc:  # noqa: BLE001 - shown to the user; the run log keeps it too
            error, code = f"Could not make a study list: {exc}", 502
    ctx = page_context(
        request, profile, job=job, study_error=error, **_study_context(profile, job_id)
    )
    return HTMLResponse(get_env(request).get_template("_study.html").render(**ctx), code)


@router.post("/track/{job_id}", response_class=HTMLResponse, response_model=None)
def track_status(
    request: Request,
    job_id: int,
    status: str = Form(""),
    profile: Profile = Depends(profile_dep),
) -> Response:
    if not status:
        return _render_detail(request, profile, job_id, error="Pick a status to move to.", code=400)
    try:
        apply_status(profile.db_path, job_id, status)
    except InvalidStatusTransitionError as e:
        return _render_detail(request, profile, job_id, error=str(e), code=400)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return RedirectResponse(f"/p/{profile.slug}/job/{job_id}", status_code=303)
