"""Helpers shared across the web route modules."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import nh3
import yaml
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup

from shortlist import onboarding, paths, profiles, state
from shortlist.config import Prefs, load_prefs
from shortlist.profiles import Profile
from shortlist.ranker.hard_filter import passes
from shortlist.store import db as store_db
from shortlist.store.db import transition_status, update_application
from shortlist_web import activity, static_urls, tours


def get_env(request: Request) -> Environment:
    templates_dir: Path = request.app.state.templates_dir
    env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True)
    env.globals["highlighted"] = highlighted
    env.globals["strong_match"] = STRONG_MATCH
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


def profile_dep(request: Request, slug: str) -> Profile:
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
    # Only the admin's visits count: a person signed in to their own profile
    # must not change where the admin lands.
    account = getattr(request.state, "account", None)
    if (account is None or account.admin) and state.get_last_profile() != prof.slug:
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
    # Set by the login middleware; None while no logins exist (everyone is admin).
    account = getattr(request.state, "account", None)
    is_admin = account is None or account.admin
    visible = profiles.list_profiles()
    if account is not None and not account.admin:
        visible = [p for p in visible if account.can_see(p.slug)]
    context: dict[str, object] = {
        "request": request,
        "active": profile,
        "account": account,
        "is_admin": is_admin,
        "counts": nav_counts(profile),
        "all_profiles": visible,
        "switch_suffix": suffix,
        "section": section,
        "activity": activity.build(request.app, profile, with_sources=suffix == "/"),
        "setup": setup,
        "from_start": from_start,
        "step": setup.step(step_key) if from_start and step_key else None,
        **extra,
    }
    # After `extra`, so pages that pass their own section (People, Logins) count.
    context.setdefault("help_anchor", _HELP_ANCHORS.get(str(context["section"]), ""))
    # This page's walkthrough. A page can name its own (`tour="job"`), or none (`tour=""`).
    shown = str(context["section"])
    tour_key = context.get("tour", _TOUR_FOR_SECTION.get(shown, shown))
    tour = tours.TOURS.get(str(tour_key))
    if tour is not None and tour.key in tours.ADMIN_ONLY and not is_admin:
        tour = None
    context["tour"] = tour
    context["tour_payload"] = tours.payload(tour, f"/p/{profile.slug}", is_admin) if tour else None
    return context


# The Jobs list's default "Posted within" window, in days.
DEFAULT_MAX_AGE = 365
# Applications still in play: the Applications count in the sidebar.
OPEN_APPLICATION_STATUSES = ("applied", "screen", "interview", "offer")
_NEW_DAYS = 7


def prefs_or_none(profile: Profile) -> Prefs | None:
    """The person's prefs, or None (show everything) if prefs.yaml won't load."""
    try:
        return load_prefs(profile.prefs_path)
    except (OSError, ValueError, yaml.YAMLError):  # ValidationError is a ValueError
        return None


@dataclass(frozen=True)
class NavCounts:
    fits: int  # jobs the Jobs list shows with its default filters
    new_this_week: int  # of those, posted in the last week
    applications: int  # jobs applied to and still in play


def nav_counts(profile: Profile) -> NavCounts:
    """The numbers beside Jobs and Applications in the sidebar. One query each."""
    prefs = prefs_or_none(profile)
    jobs = store_db.list_jobs(profile.db_path, max_age_days=DEFAULT_MAX_AGE)
    fitting = [j for j in jobs if prefs is None or passes(j, prefs)]
    week_ago = datetime.now(UTC) - timedelta(days=_NEW_DAYS)
    new = sum(
        j.posted_at is not None
        and (j.posted_at if j.posted_at.tzinfo else j.posted_at.replace(tzinfo=UTC)) >= week_ago
        for j in fitting
    )
    applications = store_db.count_in_status(profile.db_path, OPEN_APPLICATION_STATUSES)
    return NavCounts(fits=len(fitting), new_this_week=new, applications=applications)


# Which sidebar link a path belongs to; a job's detail page is part of Jobs.
_SECTIONS = {"": "jobs", "job": "jobs"}
# Each sidebar section's part of the help page (`help.html` ids). A page can
# pass its own `help_anchor` to page_context, as a job's page does.
_HELP_ANCHORS = {
    "jobs": "jobs",
    "applications": "applications",
    "resume": "resume",
    "sources": "sources",
    "settings": "preferences",
    "costs": "costs",
    "logs": "logs",
    "start": "how",
    "people": "account",
    "logins": "account",
}
# Sections whose walkthrough (`tours.TOURS` key) isn't named after them.
_TOUR_FOR_SECTION = {"settings": "preferences"}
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
