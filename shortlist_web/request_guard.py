"""Which requests the local web app accepts: Host allowlist and CSRF check.

Shortlist listens on the person's own machine. Two attacks matter:

- DNS rebinding: a page on evil.example re-points its name at 127.0.0.1 and
  then talks to the app as "same origin" (Host and Origin both evil.example).
  So the Host header must name a known host, whatever the Origin says.
- Cross-site requests: a page elsewhere posts a form to localhost. So
  state-changing requests must come from a page served by this app.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from starlette.requests import Request

ALLOWED_HOSTS_ENV = "SHORTLIST_ALLOWED_HOSTS"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def allowed_hosts() -> frozenset[str]:
    """Loopback names plus any extra hosts (for LAN use) from the env var."""
    extra = os.environ.get(ALLOWED_HOSTS_ENV, "")
    names = (name.strip().lower().strip("[]") for name in extra.split(","))
    return _LOCAL_HOSTS | {name for name in names if name}


def _hostname(netloc: str) -> str:
    """The host part of `host[:port]`, without IPv6 brackets ("" if unparsable)."""
    try:
        return urlsplit(f"//{netloc}").hostname or ""
    except ValueError:
        return ""


def host_allowed(request: Request, allowed: frozenset[str]) -> bool:
    return _hostname(request.headers.get("host", "")) in allowed


def is_cross_site(request: Request, allowed: frozenset[str]) -> bool:
    """True when a request was sent by a page that this app did not serve.

    The browser's own Sec-Fetch-Site verdict wins when present. Otherwise
    Origin (or Referer) must be an allowed host and match the request's Host,
    port included. A request with none of these headers (CLI, curl, tests)
    is not from a browser page and is allowed; `Origin: null` never matches.
    """
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site in ("same-origin", "none"):
        return False
    if fetch_site == "cross-site":
        return True
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source:
        return False
    try:
        netloc = urlsplit(source).netloc.lower()
    except ValueError:  # malformed, e.g. a broken IPv6 literal
        return True
    return _hostname(netloc) not in allowed or netloc != request.headers.get("host", "").lower()
