"""Helpers shared across the web route modules."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

import nh3
import yaml
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup

from shortlist import onboarding, paths, profiles, state
from shortlist.profiles import Profile
from shortlist.store.db import transition_status, update_application
from shortlist_web import activity, static_urls


def get_env(request: Request) -> Environment:
    templates_dir: Path = request.app.state.templates_dir
    env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True)
    env.globals["highlighted"] = highlighted
    known: dict[str, str] = getattr(request.app.state, "static_versions", {})
    env.globals["static_url"] = lambda name: static_urls.url(name, known)
    env.filters["ago"] = ago
    env.filters["when"] = activity.friendly_time
    return env


def _plural(n: int, unit: str) -> str:
    return f"{n} {unit}{'' if n == 1 else 's'} ago"


def ago(when: datetime | None, now: datetime | None = None) -> str:
    """How long ago, in words a person reads at a glance: "2 days ago"."""
    if when is None:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    days = ((now or datetime.now(UTC)) - when).days
    if days < 1:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return _plural(days, "day")
    if days < 60:
        return _plural(days // 7, "week")
    if days < 365:
        return _plural(days // 30, "month")
    return _plural(days // 365, "year")


# Scores at or above this, on jobs that fit, get the highlighter. Cosine
# scores for a good resume match tend to sit in the 60s and 70s, so the top
# band starts here rather than at 80.
STRONG_MATCH = 75


def highlighted(score: int | None, fits: bool) -> bool:
    """Whether a job's score gets the highlighter: it fits and is a strong match."""
    return fits and score is not None and score >= STRONG_MATCH


# Formatting a job board's HTML may use. Anything else (script, img, style,
# event handlers, javascript: links) is dropped.
_DESCRIPTION_TAGS = {
    "a", "b", "blockquote", "br", "code", "em", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "i", "li", "ol", "p", "pre", "strong", "u", "ul",
}  # fmt: skip


def safe_description(text: str | None) -> Markup:
    """A job description as HTML that is safe to render.

    Some sources store the board's raw HTML, others plain text, so allowlisted
    tags survive and everything else is escaped or removed.
    """
    return Markup(nh3.clean(text or "", tags=_DESCRIPTION_TAGS, attributes={"a": {"href"}}))


def toast(
    request: Request,
    message: str,
    severity: str,
    *,
    code: int = 200,
    link: tuple[str, str] | None = None,
    trigger: str = "",
) -> HTMLResponse:
    """Render the `#toast` partial, with an optional (href, text) link to the fix.

    Autoescaping keeps user-supplied text inert. `trigger` names an HTMX event
    to fire on the page ("run-started" wakes the activity panel).
    """
    link_href, link_text = link or ("", "")
    html = (
        get_env(request)
        .get_template("_toast.html")
        .render(message=message, severity=severity, link_href=link_href, link_text=link_text)
    )
    headers = {"HX-Trigger": trigger} if trigger else None
    return HTMLResponse(html, status_code=code, headers=headers)


def profile_dep(slug: str) -> Profile:
    """Resolve the `{slug}` path parameter, 404ing rather than falling back.

    A stale or mistyped link must never act on a different person's data. A
    malformed slug (``load`` -> ``profile_dirs`` -> ``validate_slug``, which
    raises ``InvalidSlugError`` before any not-found check runs) is just as
    unknown as a well-formed absent one, so every ``ProfileError`` — not only
    ``ProfileNotFoundError`` — 404s here instead of propagating as a 500.

    Also records `slug` as the last-*used* profile — every page view resolves
    through here, which is the whole point: "most recently used", not "most
    recently created". Read before write so a normal page view does not
    rewrite state.yaml on every request, only on an actual switch.
    """
    try:
        prof = profiles.load(slug)
    except profiles.ProfileError as exc:
        raise HTTPException(status_code=404, detail=f"no profile {slug!r}") from exc
    if state.get_last_profile() != prof.slug:
        state.set_last_profile(prof.slug)
    return prof


def switch_suffix(request: Request, profile: Profile) -> str:
    """The part of the current path after `/p/<slug>`, for the profile switcher.

    Switching rewrites the slug in the current path rather than always
    landing on the job list, so you stay on the same page for a different
    person. Falls back to "/" (that profile's job list) when the current
    path cannot be mapped cleanly - e.g. it does not start with this
    profile's own prefix.
    """
    prefix = f"/p/{profile.slug}"
    path = request.url.path
    if path == prefix:
        return "/"
    if path.startswith(prefix + "/"):
        return path[len(prefix) :]
    return "/"


def page_context(request: Request, profile: Profile, **extra: object) -> dict[str, object]:
    """Common template variables for any profile-scoped page.

    Calls `list_profiles()` fresh on every render rather than caching it -
    each call re-walks (and, via `load()`, repairs) every profile on disk.
    Deliberate, per the design spec's "repair, don't hide": a profile fixed
    up by hand between requests should show up fixed on the very next page
    view, not after a server restart.
    """
    suffix = switch_suffix(request, profile)
    section = section_for(suffix)
    setup = onboarding.progress(profile, paths.config_path())
    from_start = request.query_params.get("from") == "start"
    step_key = _STEP_FOR_SECTION.get(section)
    return {
        "request": request,
        "active": profile,
        "all_profiles": profiles.list_profiles(),
        "switch_suffix": suffix,
        "section": section,
        "activity": activity.build(request.app, profile),
        "setup": setup,
        "from_start": from_start,
        "step": setup.step(step_key) if from_start and step_key else None,
        **extra,
    }


# Which sidebar link a path belongs to; a job's detail page is part of Jobs.
_SECTIONS = {"": "jobs", "job": "jobs"}
# The checklist step each guided page (?from=start) helps with.
_STEP_FOR_SECTION = {"resume": "resume", "settings": "prefs", "sources": "sources"}
# Where a save may send the person afterwards. Never a free-form URL.
_NEXT_PAGES = {"start": "/start"}


def saved_redirect(profile: Profile, next_page: object, default: str) -> RedirectResponse:
    """Post/redirect/get after a save: to an allowlisted `next` page, else `default`."""
    suffix = _NEXT_PAGES.get(next_page) if isinstance(next_page, str) else None
    target = f"/p/{profile.slug}{suffix}" if suffix else default
    return RedirectResponse(target, status_code=303)


def section_for(suffix: str) -> str:
    """The sidebar section for a path suffix like "/settings" or "/job/12"."""
    first = suffix.strip("/").split("/", 1)[0]
    return _SECTIONS.get(first, first)


# Statuses in the order a search moves through them, for "Move to" lists.
STATUS_ORDER = ("tailored", "applied", "screen", "interview", "offer", "rejected", "withdrawn")


def in_status_order(statuses: Iterable[str]) -> list[str]:
    """`statuses` sorted along the search, not alphabetically."""
    wanted = set(statuses)
    return [s for s in STATUS_ORDER if s in wanted]


def apply_status(db_path: Path, job_id: int, status: str) -> None:
    """Persist a status transition, stamping application metadata on ``applied``.

    Raises InvalidStatusTransitionError when the move is not allowed.
    """
    transition_status(db_path, job_id, status)  # type: ignore[arg-type]
    if status == "applied":
        update_application(
            db_path,
            job_id,
            applied_at=datetime.now(UTC),
            applied_via="web",
        )


def write_with_backup(path: Path, text: str) -> None:
    """Copy the current file to `.bak`, then write `text`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.with_name(path.name + ".bak").write_text(path.read_text())
    path.write_text(text)


def current_prefs(profile: Profile) -> dict[str, object]:
    """prefs.yaml as a plain dict, or {} when it's missing or not valid YAML.

    Forms that edit part of the prefs merge into this, so fields they don't
    show survive a save.
    """
    try:
        data = yaml.safe_load(profile.prefs_path.read_text())
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}
