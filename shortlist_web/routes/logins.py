"""Signing in and out, and the admin's Logins page. These routes are not profile-scoped."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from shortlist import accounts, profiles
from shortlist_web import auth
from shortlist_web.routes._shared import get_env, page_context

router = APIRouter()


def _login_page(
    request: Request, *, error: str = "", username: str = "", code: int = 200
) -> Response:
    html = (
        get_env(request)
        .get_template("login.html")
        .render(
            request=request,
            error=error,
            username=username,
            next=auth.safe_next(request.query_params.get("next")),
        )
    )
    return HTMLResponse(html, status_code=code)


@router.get("/login", response_class=HTMLResponse, response_model=None)
def login_form(request: Request) -> Response:
    if not accounts.logins_required():
        return RedirectResponse("/", status_code=303)
    return _login_page(request)


@router.post("/login", response_class=HTMLResponse, response_model=None)
def login(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next: str = Form(""),
) -> Response:
    address = request.client.host if request.client else ""
    if auth.throttled(address, username):
        message = "Too many wrong passwords. Wait 15 minutes, then try again."
        return _login_page(request, error=message, username=username, code=429)
    account = accounts.authenticate(username, password)
    if account is None:
        auth.record_failure(address, username)
        message = "That username and password don't match."
        return _login_page(request, error=message, username=username, code=401)
    auth.clear_failures(address, username)
    response = RedirectResponse(auth.safe_next(next), status_code=303)
    auth.sign_in(response, request, account)
    return response


@router.post("/logout", response_model=None)
def logout() -> Response:
    response = RedirectResponse("/login", status_code=303)
    auth.sign_out(response)
    return response


# What a save says afterwards. A fixed list, so a link can't put words on the page.
_NOTES = {
    "added": "Login added.",
    "password": "New password saved. That login is signed out everywhere else.",
    "removed": "Login removed.",
}


def _saved(kind: str) -> RedirectResponse:
    return RedirectResponse(f"/logins?saved={kind}", status_code=303)


def _logins_page(request: Request, *, error: str = "", note: str = "", code: int = 200) -> Response:
    try:
        shell = page_context(request, profiles.resolve(), section="logins")
    except profiles.ProfileError:
        shell = {"request": request}
    html = (
        get_env(request)
        .get_template("logins.html")
        .render(
            **shell,
            logins=accounts.load(),
            people=profiles.list_profiles(),
            min_length=accounts.MIN_PASSWORD_LENGTH,
            error=error,
            note=note,
        )
    )
    return HTMLResponse(html, status_code=code)


@router.get("/logins", response_class=HTMLResponse, response_model=None)
def logins_view(request: Request, saved: str = "") -> Response:
    return _logins_page(request, note=_NOTES.get(saved, ""))


@router.post("/logins", response_class=HTMLResponse, response_model=None)
def add_login(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    role: str = Form("person"),
    profile: str = Form(""),
) -> Response:
    first = not accounts.logins_required()
    if first and not auth.from_this_machine(request):
        # Until a login exists the app is open, so whoever made the first one
        # would own it. Only the person sitting at this computer may.
        message = "Turn on logins from the computer Shortlist runs on, at http://localhost:8765."
        return _logins_page(request, error=message, code=403)
    # The first login must be an admin, or nobody could manage the rest.
    admin = first or role == "admin"
    if not admin and profile not in {p.slug for p in profiles.list_profiles()}:
        return _logins_page(request, error="Pick one of the people listed.", code=400)
    try:
        account = accounts.add(username, password, admin=admin, profile=profile or None)
    except accounts.AccountError as exc:
        return _logins_page(request, error=str(exc), code=400)
    response = _saved("added")
    if first:
        # Logins are on from now on; sign in the person who turned them on.
        auth.sign_in(response, request, account)
    return response


@router.post("/logins/{username}/password", response_class=HTMLResponse, response_model=None)
def change_password(request: Request, username: str, password: str = Form("")) -> Response:
    try:
        account = accounts.set_password(username, password)
    except accounts.AccountError as exc:
        return _logins_page(request, error=str(exc), code=400)
    response = _saved("password")
    me = getattr(request.state, "account", None)
    if me is not None and me.username == account.username:
        # A new password signs out every browser; keep this one signed in.
        auth.sign_in(response, request, account)
    return response


@router.post("/logins/{username}/delete", response_class=HTMLResponse, response_model=None)
def delete_login(request: Request, username: str) -> Response:
    try:
        accounts.remove(username)
    except accounts.AccountError as exc:
        return _logins_page(request, error=str(exc), code=400)
    return _saved("removed")
