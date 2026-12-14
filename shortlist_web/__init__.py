"""Shortlist web layer — FastAPI + HTMX frontend."""

from __future__ import annotations

from shortlist_web.app import create_app

__all__ = ["create_app", "run_web"]


def run_web(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Launch uvicorn with the Shortlist FastAPI app."""
    import uvicorn

    # A wildcard bind has no single name to trust; LAN names then come from
    # $SHORTLIST_ALLOWED_HOSTS.
    extra = () if host in ("0.0.0.0", "::") else (host,)
    uvicorn.run(create_app(extra_hosts=extra), host=host, port=port)
