"""Sign-in sessions and who may open which page.

The session is a signed cookie holding the username, the account's
session_id and an expiry. The signing key lives in the config dir
(mode 600) and is made on first use. Nothing session-related is kept in
memory, so a restart doesn't sign anyone out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict, deque

from starlette.requests import Request
from starlette.responses import Response

from shortlist import accounts, paths
from shortlist.accounts import Account

COOKIE = "shortlist_session"
SESSION_SECONDS = 30 * 24 * 3600

# Wrong passwords allowed in the window before sign-in pauses: per username
# from one address, and in total from one address. Keyed by address too, so
# someone elsewhere can't lock the admin out by guessing at their username.
MAX_FAILURES = 5
MAX_FAILURES_PER_ADDRESS = 20
FAILURE_WINDOW_S = 15 * 60
_MAX_TRACKED = 10_000  # forget everything past this, so guessing can't fill memory
_failures: dict[str, deque[float]] = defaultdict(deque)

_KEY_BYTES = 32


def _secret() -> bytes:
    """The signing key, made on first use. Written whole before it appears."""
    path = paths.config_dir() / "session.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"session.key.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(secrets.token_hex(_KEY_BYTES))
        try:
            os.link(tmp, path)  # fails if another request made the key first
        except FileExistsError:
            pass
        finally:
            tmp.unlink()
    key = path.read_text().strip().encode()
    if len(key) < _KEY_BYTES:
        raise RuntimeError(f"{path} is too short to sign sessions; delete it to make a new one.")
    return key


def _sign(payload: bytes) -> str:
    return hmac.new(_secret(), payload, hashlib.sha256).hexdigest()


def session_token(account: Account, now: float | None = None) -> str:
    expires = int((now or time.time()) + SESSION_SECONDS)
    body = json.dumps({"u": account.username, "s": account.session_id, "e": expires})
    payload = base64.urlsafe_b64encode(body.encode())
    return f"{payload.decode()}.{_sign(payload)}"


def account_for(token: str | None, now: float | None = None) -> Account | None:
    """The signed-in account, or None for a missing, forged, stale or expired token."""
    if not token or "." not in token:
        return None
    payload, signature = token.rsplit(".", 1)
    # Compared as bytes: a str holding non-ASCII would make compare_digest raise.
    expected = _sign(payload.encode()).encode()
    if not hmac.compare_digest(signature.encode(), expected):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(payload))
        username, session_id, expires = str(data["u"]), str(data["s"]), int(data["e"])
    except (ValueError, KeyError, TypeError):
        return None
    if expires < (now or time.time()):
        return None
    account = accounts.find(username)
    if account is None or not hmac.compare_digest(account.session_id, session_id):
        return None
    return account


def sign_in(response: Response, request: Request, account: Account) -> None:
    response.set_cookie(
        COOKIE,
        session_token(account),
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        # Behind an HTTPS proxy (a tunnel), uvicorn's proxy headers make this https.
        secure=request.url.scheme == "https",
    )


def sign_out(response: Response) -> None:
    response.delete_cookie(COOKIE)


def _keys(address: str, username: str) -> tuple[str, str]:
    return f"{address}|{username.strip().lower()}", address


def _recent(key: str, now: float) -> int:
    times = _failures.get(key)
    while times and times[0] < now - FAILURE_WINDOW_S:
        times.popleft()
    return len(times) if times else 0


def throttled(address: str, username: str, now: float | None = None) -> bool:
    """Whether this address has had too many wrong passwords recently."""
    now = now or time.time()
    pair, addr = _keys(address, username)
    return _recent(pair, now) >= MAX_FAILURES or _recent(addr, now) >= MAX_FAILURES_PER_ADDRESS


def _prune(now: float) -> None:
    """Keep memory bounded without wiping counts that still matter.

    Expired entries go first; if that isn't enough, the least recently
    failed ones, never a blanket reset an attacker could trigger on purpose.
    """
    for key in [
        k for k, times in _failures.items() if not times or times[-1] < now - FAILURE_WINDOW_S
    ]:
        del _failures[key]
    if len(_failures) > _MAX_TRACKED:
        by_age = sorted(_failures, key=lambda k: _failures[k][-1])
        for key in by_age[: len(_failures) - _MAX_TRACKED]:
            del _failures[key]


def record_failure(address: str, username: str, now: float | None = None) -> None:
    now = now or time.time()
    if len(_failures) > _MAX_TRACKED:
        _prune(now)
    for key in _keys(address, username):
        _failures[key].append(now)


def clear_failures(address: str, username: str) -> None:
    _failures.pop(_keys(address, username)[0], None)


_LOOPBACK = frozenset({"127.0.0.1", "::1"})


def from_this_machine(request: Request) -> bool:
    """Whether the request came from this computer, not over the network."""
    return request.client is not None and request.client.host in _LOOPBACK


def is_open_path(path: str) -> bool:
    """Pages anyone may open without signing in."""
    return path == "/login" or path.startswith("/static/")


def safe_next(target: str | None) -> str:
    """A same-site path to return to after signing in, never another site."""
    if target and target.startswith("/") and not target.startswith(("//", "/\\")):
        return target
    return "/"


def _admin_only(path: str) -> bool:
    """Pages for managing logins, people and the shared settings."""
    if path.startswith(("/logins", "/profiles")):
        return True
    parts = path.split("/", 4)  # ["", "p", slug, "settings", "config..."]
    if len(parts) < 5 or parts[1] != "p" or parts[3] != "settings":
        return False
    return parts[4].startswith("config")


def may_open(account: Account, path: str) -> bool:
    """Whether `account` may open `path`. Anything not listed is admin-only."""
    if account.admin:
        return True
    if path in ("/", "/logout", "/places"):
        return True
    if _admin_only(path):
        return False
    parts = path.split("/", 3)
    return len(parts) >= 3 and parts[1] == "p" and account.can_see(parts[2])
