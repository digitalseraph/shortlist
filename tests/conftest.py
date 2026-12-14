"""Shared test setup."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _allow_testclient_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """FastAPI's TestClient sends `Host: testserver`; production only trusts loopback."""
    monkeypatch.setenv("SHORTLIST_ALLOWED_HOSTS", "testserver")


@pytest.fixture(autouse=True)
def _ignore_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never load the developer's real .env (API keys) into a test run."""
    monkeypatch.setenv("SHORTLIST_NO_DOTENV", "1")
