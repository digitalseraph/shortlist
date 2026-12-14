"""Shared test setup."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _allow_testclient_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """FastAPI's TestClient sends `Host: testserver`; production only trusts loopback."""
    monkeypatch.setenv("SHORTLIST_ALLOWED_HOSTS", "testserver")
