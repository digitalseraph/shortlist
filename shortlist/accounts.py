"""Logins for the web app: who may sign in, and which person's profile they see.

Stored in ``<config dir>/accounts.json`` (mode 600). While the file holds no
accounts, the web app needs no login, as before. Once one exists, everyone
signs in. An admin sees everyone and the shared settings; anyone else sees
only the one profile their login is tied to.

Passwords are hashed with scrypt from the standard library, so there is no
extra dependency. Each account carries a random ``session_id`` that its
sign-in cookie must match. A new password gets a new one, which signs that
login out everywhere, and a login removed and added again under the same name
never revives the old cookies.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from shortlist import paths

MIN_PASSWORD_LENGTH = 12
_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")

# Read-change-write of accounts.json happens under this, so two saves at once
# (the web server's threads) can't lose one another's change.
_LOCK = threading.Lock()

# scrypt cost: 2**15 x 8 needs 32 MiB and about 0.1 s, OWASP's minimum.
_N, _R, _P = 2**15, 8, 1
_MAXMEM = 64 * 1024 * 1024


class AccountError(ValueError):
    """A login could not be added or changed; the message says why."""


@dataclass(frozen=True)
class Account:
    username: str
    password_hash: str
    admin: bool
    profile: str | None  # the profile a non-admin sees; None for an admin
    session_id: str = ""

    def can_see(self, slug: str) -> bool:
        return self.admin or self.profile == slug


def accounts_path() -> Path:
    return paths.config_dir() / "accounts.json"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM)
    salt_b64 = base64.b64encode(salt).decode()
    return f"scrypt${_N}${_R}${_P}${salt_b64}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _scheme, n, r, p, salt, digest = stored.split("$")
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=_MAXMEM,
            dklen=len(expected),
        )
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


# Checked against when the username is unknown, so a wrong name takes as long
# as a wrong password and the timing doesn't reveal which logins exist.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def load() -> list[Account]:
    path = accounts_path()
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    return [Account(**item) for item in data.get("accounts", [])]


def save(accounts: list[Account]) -> None:
    """Write atomically, readable only by this user (the file holds password hashes)."""
    path = accounts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump({"accounts": [asdict(a) for a in accounts]}, fh, indent=2)
    os.replace(tmp, path)


def logins_required() -> bool:
    return bool(load())


def find(username: str) -> Account | None:
    name = username.strip().lower()
    return next((a for a in load() if a.username == name), None)


def authenticate(username: str, password: str) -> Account | None:
    account = find(username)
    ok = verify_password(password, account.password_hash if account else _DUMMY_HASH)
    return account if account and ok else None


def _check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AccountError(f"Use a password of at least {MIN_PASSWORD_LENGTH} characters.")


def add(username: str, password: str, *, admin: bool, profile: str | None) -> Account:
    name = username.strip().lower()
    if not _USERNAME.match(name):
        raise AccountError(
            "Use a username of lowercase letters, numbers, dots, dashes or underscores."
        )
    if not admin and not profile:
        raise AccountError("Pick the person this login can see.")
    _check_password(password)
    account = Account(
        name, hash_password(password), admin, None if admin else profile, _new_session_id()
    )
    with _LOCK:
        accounts = load()
        if any(a.username == name for a in accounts):
            raise AccountError(f"There is already a login called {name}.")
        save([*accounts, account])
    return account


def _new_session_id() -> str:
    return secrets.token_urlsafe(16)


def set_password(username: str, password: str) -> Account:
    """Change a password and sign that login out of every browser."""
    _check_password(password)
    new_hash = hash_password(password)
    with _LOCK:
        accounts = load()
        for i, a in enumerate(accounts):
            if a.username == username:
                updated = replace(a, password_hash=new_hash, session_id=_new_session_id())
                save([*accounts[:i], updated, *accounts[i + 1 :]])
                return updated
    raise AccountError(f"There is no login called {username}.")


def remove(username: str) -> None:
    """Remove a login. The last admin always stays: removing it would open the app."""
    with _LOCK:
        accounts = load()
        target = next((a for a in accounts if a.username == username), None)
        if target is None:
            raise AccountError(f"There is no login called {username}.")
        rest = [a for a in accounts if a.username != username]
        if target.admin and not any(a.admin for a in rest):
            raise AccountError("Keep at least one admin login, or nobody can manage logins.")
        save(rest)


def remove_for_profile(slug: str) -> None:
    """Drop the logins tied to a profile that is being deleted."""
    with _LOCK:
        accounts = load()
        # Admins have no profile, so this never removes the last admin.
        kept = [a for a in accounts if a.admin or a.profile != slug]
        if len(kept) != len(accounts):
            save(kept)
