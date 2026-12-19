"""Background-task action endpoints: fetch, rank, tailor, stop, status."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Any

import yaml
from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import HTMLResponse

from shortlist import budget, paths
from shortlist.config import Config, Prefs, load_config, load_prefs
from shortlist.profiles import Profile
from shortlist.sources import catalog
from shortlist.store import db as store_db
from shortlist.store import runs
from shortlist_tui.workers import auto_rank, fetch_all, rank_all, rerank_selected, tailor_one
from shortlist_web import activity
from shortlist_web.routes._shared import get_env, profile_dep, toast

router = APIRouter()

# Fired by every button that starts a run, so the activity panel starts polling.
_STARTED = "run-started"

_LOG_MAX = 200


def _append_log(app: Any, slug: str, entry: str) -> None:
    """Append a task-log line tagged with the profile that caused it."""
    from datetime import datetime as _dt

    log: list[tuple[str, str, str]] = app.state.task_log
    stamp = _dt.now().strftime("%H:%M:%S")
    log.append((slug, stamp, entry))
    if len(log) > _LOG_MAX:
        app.state.task_log = log[-_LOG_MAX:]


def _progress(app: Any, slug: str) -> Any:
    """Build a progress callback that tags each message with the profile."""
    return lambda msg: _append_log(app, slug, msg)


# ---------------------------------------------------------------------------
# Run guard: one run of each kind per person at a time
# ---------------------------------------------------------------------------

# Names for "already running" messages.
_RUN_NAMES = {
    "fetch": "A job search",
    "rank": "Scoring",
    "rerank": "An AI double-check",
    "tailor": "Tailoring",
}

_CLAIM_LOCK = threading.Lock()


def _claim(app: Any, profile: Profile, kind: str) -> bool:
    """Reserve `kind` for this person, or return False if one is already going.

    The in-process set closes the gap between this check and the background
    task writing its run row; `runs.active` also sees TUI and CLI runs.
    """
    key = (profile.slug, kind)
    with _CLAIM_LOCK:
        claims: set[tuple[str, str]] = app.state.run_claims
        if key in claims or runs.active(profile.db_path, kind) is not None:
            return False
        claims.add(key)
        return True


def _release(app: Any, slug: str, kind: str) -> None:
    with _CLAIM_LOCK:
        app.state.run_claims.discard((slug, kind))


def _busy(request: Request, profile: Profile, kind: str) -> HTMLResponse:
    name = _RUN_NAMES[kind]
    message = f"{name} is already running for {profile.display_name}. Wait for it to finish."
    return toast(request, message, "error", code=409, link=(f"/p/{profile.slug}/logs", "See log"))


def _in_background(app: Any, slug: str, kind: str, label: str, work: Callable[[], str]) -> bool:
    """Run `work` after the response, log its outcome and free the run guard.

    Returns whether `work` finished without raising (a stopped run did not).

    `work` closes over the profile's slug, paths and settings captured by the
    request handler at enqueue time. It must never re-resolve a profile (e.g.
    via `profiles.resolve()`): the active profile can change before it runs,
    and a background task must finish against the person it started for.
    """
    try:
        _append_log(app, slug, f"{label} done: {work()}")
        return True
    except runs.RunCancelled as exc:
        _append_log(app, slug, f"{label} stopped: {exc}")
        return False
    except Exception as exc:  # noqa: BLE001 - logged for the person to see
        _append_log(app, slug, f"{label} error: {exc}")
        return False
    finally:
        _release(app, slug, kind)


def _config_or_toast(request: Request) -> Config | HTMLResponse:
    """Load the shared config.yaml, or a 400 toast naming how to create it.

    A fresh install created entirely through the web UI has no config.yaml
    yet; `load_config` would raise FileNotFoundError and surface as a bare
    500. The CLI guards this same gap with "run `shortlist config init`
    first" (cli.py) — this is the web equivalent.
    """
    cfg_path = paths.config_path()
    if not cfg_path.exists():
        return toast(
            request,
            f"{cfg_path} not found. Create it from Settings, or run `shortlist config init`",
            "error",
            code=400,
        )
    return load_config(cfg_path)


def _prefs_or_toast(request: Request, profile: Profile) -> Prefs | HTMLResponse:
    """The person's prefs, or a 400 toast linking to Settings when they won't load."""
    try:
        return load_prefs(profile.prefs_path)
    except (OSError, ValueError, yaml.YAMLError) as exc:  # ValidationError is a ValueError
        return toast(
            request,
            f"Your preferences could not be loaded ({exc}). Fix them under Settings.",
            "error",
            code=400,
            link=(f"/p/{profile.slug}/settings", "Open settings"),
        )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("/fetch", response_class=HTMLResponse)
def fetch(
    background: BackgroundTasks,
    request: Request,
    profile: Profile = Depends(profile_dep),
) -> HTMLResponse:
    prefs = _prefs_or_toast(request, profile)
    if isinstance(prefs, HTMLResponse):
        return prefs
    if not any(catalog.is_enabled(prefs, info) for info in catalog.built()):
        return toast(
            request,
            "No job sources are switched on, so there is nothing to search.",
            "error",
            code=400,
            link=(f"/p/{profile.slug}/sources", "Choose sources"),
        )
    if not _claim(request.app, profile, "fetch"):
        return _busy(request, profile, "fetch")
    background.add_task(_fetch_then_rank, request.app, profile, prefs)
    return toast(request, "Finding new jobs. You can keep working.", "info", trigger=_STARTED)


def _fetch_then_rank(app: Any, profile: Profile, prefs: Prefs) -> None:
    """Fetch, then (if it succeeded) the free cosine rank as its own run."""
    slug, db_path = profile.slug, profile.db_path
    progress = _progress(app, slug)
    fetched = _in_background(
        app, slug, "fetch", "fetch", lambda: fetch_all(db_path, prefs, progress=progress)
    )
    if fetched:
        score_new_jobs(app, profile, prefs)


def score_new_jobs(app: Any, profile: Profile, prefs: Prefs) -> None:
    """The free cosine rank as its own run, unless a rank is already going."""
    slug = profile.slug
    if not _claim(app, profile, "rank"):
        _append_log(app, slug, "auto-rank skipped: a rank is already running")
        return
    _in_background(
        app,
        slug,
        "rank",
        "auto-rank",
        lambda: auto_rank(
            profile.db_path, prefs, profile.resume_path, progress=_progress(app, slug)
        ),
    )


def _paid_setup(
    request: Request, profile: Profile, *, need_key: bool = True
) -> tuple[Config, Prefs, Any] | HTMLResponse:
    """Config, prefs and (if `need_key`) an Anthropic client, or a toast naming the gap."""
    cfg = _config_or_toast(request)
    if isinstance(cfg, HTMLResponse):
        return cfg
    prefs = _prefs_or_toast(request, profile)
    if isinstance(prefs, HTMLResponse):
        return prefs
    if not profile.resume_path.exists():
        return toast(request, f"resume not found at {profile.resume_path}", "error", code=400)
    if not need_key:
        return cfg, prefs, None
    key = os.environ.get(cfg.anthropic.key_env_var, "")
    if not key:
        return toast(request, f"{cfg.anthropic.key_env_var} not set", "error", code=400)
    over = budget.over_budget(cfg.budget)
    if over:
        return toast(
            request, over, "error", code=400, link=(f"/p/{profile.slug}/costs", "See costs")
        )
    from anthropic import Anthropic

    return cfg, prefs, Anthropic(api_key=key)


@router.post("/rank", response_class=HTMLResponse)
def rank(
    background: BackgroundTasks,
    request: Request,
    mode: str = "no-llm",
    profile: Profile = Depends(profile_dep),
) -> HTMLResponse:
    """Run the ranking pipeline. mode='llm' uses Claude; 'no-llm' is cosine-only."""
    if mode not in ("llm", "no-llm"):
        return toast(request, f"invalid mode: {mode}", "error", code=400)
    setup = _paid_setup(request, profile, need_key=mode == "llm")
    if isinstance(setup, HTMLResponse):
        return setup
    cfg, prefs, client = setup
    if not _claim(request.app, profile, "rank"):
        return _busy(request, profile, "rank")
    app, slug, db_path, resume = request.app, profile.slug, profile.db_path, profile.resume_path
    background.add_task(
        _in_background,
        app,
        slug,
        "rank",
        "rank",
        lambda: rank_all(
            db_path,
            cfg=cfg,
            prefs=prefs,
            resume_path=resume,
            anthropic_client=client,
            progress=_progress(app, slug),
        ),
    )
    label = (
        "Scoring jobs with AI. This takes a few minutes."
        if client
        else "Scoring jobs. This takes a minute or two."
    )
    return toast(request, label, "info", trigger=_STARTED)


@router.post("/rank/selected", response_class=HTMLResponse)
def rank_selected(
    background: BackgroundTasks,
    request: Request,
    job_ids: list[int] = Form(default=[]),
    profile: Profile = Depends(profile_dep),
) -> HTMLResponse:
    """LLM-rerank the user's checkbox selection from the job list."""
    if not job_ids:
        return toast(request, "Tick at least one job to double-check.", "error", code=400)
    setup = _paid_setup(request, profile)
    if isinstance(setup, HTMLResponse):
        return setup
    cfg, prefs, client = setup
    if not _claim(request.app, profile, "rerank"):
        return _busy(request, profile, "rerank")
    app, slug, db_path, resume = request.app, profile.slug, profile.db_path, profile.resume_path
    ids = list(job_ids)
    background.add_task(
        _in_background,
        app,
        slug,
        "rerank",
        "rerank",
        lambda: rerank_selected(
            db_path,
            ids,
            cfg=cfg,
            prefs=prefs,
            resume_path=resume,
            anthropic_client=client,
            progress=_progress(app, slug),
        ),
    )
    noun = "job" if len(ids) == 1 else "jobs"
    message = f"Double-checking {len(ids)} {noun} with AI."
    return toast(request, message, "info", trigger=_STARTED)


@router.post("/tailor/{job_id}", response_class=HTMLResponse)
def tailor(
    job_id: int,
    background: BackgroundTasks,
    request: Request,
    profile: Profile = Depends(profile_dep),
) -> HTMLResponse:
    setup = _paid_setup(request, profile)
    if isinstance(setup, HTMLResponse):
        return setup
    cfg, prefs, client = setup
    if not _claim(request.app, profile, "tailor"):
        return _busy(request, profile, "tailor")
    slug, db_path, resume, out = (
        profile.slug,
        profile.db_path,
        profile.resume_path,
        profile.output_dir,
    )
    background.add_task(
        _in_background,
        request.app,
        slug,
        "tailor",
        f"tailor {job_id}",
        lambda: tailor_one(
            db_path,
            job_id,
            cfg=cfg,
            prefs=prefs,
            resume_path=resume,
            output_root=out,
            anthropic_client=client,
        ),
    )
    company = _company(db_path, job_id)
    message = f"Writing a tailored resume for {company}. About a minute."
    return toast(request, message, "info", trigger=_STARTED)


def _company(db_path: Any, job_id: int) -> str:
    """The job's employer for messages, or a neutral fallback."""
    with store_db.connect(db_path) as conn:
        row = conn.execute("SELECT company FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return str(row[0]) if row else "this job"


@router.post("/jobs/purge-untailored", response_class=HTMLResponse)
def purge_untailored(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    """Delete every job that has no tailor_outputs row. Destructive."""
    n = store_db.purge_untailored(profile.db_path)
    _append_log(request.app, profile.slug, f"purge: deleted {n} untailored job(s)")
    noun = "job" if n == 1 else "jobs"
    message = f"Deleted {n} {noun} you hadn't tailored."
    return toast(request, message, "success", trigger="run-finished")


@router.get("/activity", response_class=HTMLResponse)
def activity_panel(
    request: Request,
    profile: Profile = Depends(profile_dep),
    was_running: bool = False,
    details_open: bool = False,
    sources: bool = False,
) -> HTMLResponse:
    """The activity panel. When a run the last poll saw has ended, fire
    "run-finished" so the job list and checklist refresh themselves.

    `details_open` and `sources` come from the panel itself (hx-vals), so a
    Details list the person opened stays open across the 2 s re-renders, and
    the Jobs page keeps its per-source progress bars."""
    panel = activity.build(request.app, profile, was_running=was_running, with_sources=sources)
    finished = was_running and not panel.running
    headers = {"HX-Trigger": "run-finished"} if finished else None
    return HTMLResponse(_render_panel(request, profile, panel, details_open), headers=headers)


def _render_panel(
    request: Request, profile: Profile, panel: activity.Activity, details_open: bool
) -> str:
    return (
        get_env(request)
        .get_template("_activity.html")
        .render(request=request, active=profile, activity=panel, details_open=details_open)
    )


@router.post("/runs/{run_id}/stop", response_class=HTMLResponse)
def stop_run(
    run_id: int,
    request: Request,
    profile: Profile = Depends(profile_dep),
    details_open: bool = Form(default=False),
    sources: bool = Form(default=False),
) -> HTMLResponse:
    """Ask a run to stop at its next check point; answer with the refreshed panel.

    Run ids belong to one person's database, so another person's id is simply
    unknown here. A run that ended (or whose process died) can't be stopped.
    """
    run = runs.get(profile.db_path, run_id)
    if run is None:
        return _to_toast(toast(request, "That run was not found.", "error", code=404))
    current = runs.active(profile.db_path, run.kind)
    if current is None or current.id != run_id or not runs.request_cancel(profile.db_path, run_id):
        return _to_toast(toast(request, "That run has already finished.", "info", code=409))
    # The run may end before this renders; then say so, as a poll would.
    panel = activity.build(request.app, profile, was_running=True, with_sources=sources)
    headers = None if panel.running else {"HX-Trigger": "run-finished"}
    return HTMLResponse(_render_panel(request, profile, panel, details_open), headers=headers)


def _to_toast(response: HTMLResponse) -> HTMLResponse:
    """Show an error toast instead of swapping it into the panel the button targets."""
    response.headers["HX-Retarget"] = "#toast"
    response.headers["HX-Reswap"] = "innerHTML"
    return response


@router.get("/status", response_class=HTMLResponse)
def status(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    """The old in-memory status feed, scoped to this profile. Kept as an alias;
    pages now use /activity, which reads the saved run history."""
    log: list[tuple[str, str, str]] = list(getattr(request.app.state, "task_log", []))
    mine = [f"[{stamp}] {msg}" for slug, stamp, msg in log if slug == profile.slug]
    html = (
        get_env(request).get_template("_status.html").render(request=request, log=mine[-25:][::-1])
    )
    return HTMLResponse(html)
