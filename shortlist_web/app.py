"""FastAPI application factory for the Shortlist web layer."""

from __future__ import annotations

import importlib.resources as _ir
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from starlette.responses import PlainTextResponse, RedirectResponse, Response

from shortlist import accounts, profiles
from shortlist_web import auth, request_guard, static_urls
from shortlist_web.routes import (
    actions,
    add_job,
    applications,
    costs,
    jobs,
    logins,
    logs,
    resume,
    settings,
    sources,
    start,
)
from shortlist_web.routes import help as help_router
from shortlist_web.routes import places as places_router
from shortlist_web.routes import profiles as profiles_router

# Pages that existed before profiles were URL-scoped. A request for one of
# these bare paths is sent to the active profile's version instead of 404ing.
_BARE_PATHS = ("/", "/applications", "/costs", "/settings", "/resume", "/logs", "/sources")


def create_app(extra_hosts: Iterable[str] = ()) -> FastAPI:
    """Return a fresh FastAPI instance — call once per process (or test).

    `extra_hosts` are Host names to accept besides loopback and
    $SHORTLIST_ALLOWED_HOSTS (`shortlist web --host` passes its own).
    """
    app = FastAPI(title="Shortlist", docs_url=None, redoc_url=None)

    # In-memory task log; capped in routes/actions.py
    app.state.task_log = []
    # (slug, kind) of runs this process has started and not yet finished.
    app.state.run_claims = set()

    # Resolve bundled template + static directories via importlib.resources
    pkg = _ir.files("shortlist_web")
    templates_dir = Path(str(pkg / "templates"))
    static_dir = Path(str(pkg / "static"))

    # Make resolved paths available to routes
    app.state.templates_dir = templates_dir
    app.state.static_dir = static_dir
    # Hashed once here, so templates can version their asset URLs for free.
    app.state.static_versions = static_urls.versions(static_dir)

    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.middleware("http")
    async def _redirect_bare_paths(request: Request, call_next: Any) -> Response:
        """Send unprefixed page requests to the active profile, or to first-run setup."""
        path = request.url.path
        if path not in _BARE_PATHS:
            # call_next is typed Any (its real type lives in starlette.middleware.base
            # and varies across versions); cast narrows it back to our declared return type.
            return cast(Response, await call_next(request))
        account = getattr(request.state, "account", None)
        try:
            # A person's login always lands on their own profile.
            active = (
                profiles.load(account.profile)
                if account and not account.admin and account.profile
                else profiles.resolve()
            )
        except profiles.AmbiguousProfileError:
            # Several profiles exist and nothing (yet) says which one - let
            # the person pick, rather than sending them to create a new one.
            return RedirectResponse("/profiles", status_code=307)
        except profiles.ProfileError:
            # No profiles exist at all - this is the actual first-run case.
            return RedirectResponse("/profiles/new", status_code=307)
        # "/" itself needs the trailing slash — job_list is registered at
        # "/p/{slug}/", and a bare "/p/{slug}" would just trigger a second,
        # Starlette-issued redirect to add it back.
        suffix = "/" if path == "/" else path
        target = f"/p/{active.slug}{suffix}"
        if request.url.query:
            target = f"{target}?{request.url.query}"
        return RedirectResponse(target, status_code=307)

    @app.middleware("http")
    async def _require_login(request: Request, call_next: Any) -> Response:
        """Once any login exists, everyone signs in and sees only what their login allows."""
        path = request.url.path
        if auth.is_open_path(path) or not accounts.logins_required():
            return cast(Response, await call_next(request))
        account = auth.account_for(request.cookies.get(auth.COOKIE))
        if account is None:
            return _to_login(request)
        if not (path in _BARE_PATHS or auth.may_open(account, path)):
            # 404, like a missing profile: don't confirm what exists.
            return PlainTextResponse("Not found", 404)
        request.state.account = account
        return cast(Response, await call_next(request))

    # Registered last so it runs first, before any redirect or route.
    allowed = request_guard.allowed_hosts() | {h.lower().strip("[]") for h in extra_hosts}

    @app.middleware("http")
    async def _guard_requests(request: Request, call_next: Any) -> Response:
        """Refuse unknown Host headers (DNS rebinding) and cross-site writes (CSRF)."""
        if not request_guard.host_allowed(request, allowed):
            return PlainTextResponse(
                f"Refused: unknown host. Add it to {request_guard.ALLOWED_HOSTS_ENV} "
                "to use Shortlist from another machine.",
                400,
            )
        if request.method in request_guard.UNSAFE_METHODS and request_guard.is_cross_site(
            request, allowed
        ):
            return PlainTextResponse("Refused: this request came from another site.", 403)
        return cast(Response, await call_next(request))

    # profiles.router is unprefixed: it exists precisely for when there is no
    # active profile.
    app.include_router(profiles_router.router)
    # Place suggestions are the same for everyone, so not profile-scoped either.
    app.include_router(places_router.router)
    app.include_router(logins.router)
    for router in (
        jobs.router,
        applications.router,
        costs.router,
        actions.router,
        resume.router,
        settings.router,
        logs.router,
        sources.router,
        start.router,
        help_router.router,
        add_job.router,
    ):
        app.include_router(router, prefix="/p/{slug}")

    return app


def _to_login(request: Request) -> Response:
    """Send a signed-out visitor to the sign-in page, then back where they were."""
    here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    target = f"/login?next={quote(here)}"
    if request.headers.get("hx-request"):
        # An HTMX swap would put the sign-in page inside the current one.
        return Response(status_code=401, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)
