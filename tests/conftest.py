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


@pytest.fixture(autouse=True)
def _isolate_dirs(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never read or write the developer's real config and data (logins, resumes, jobs).

    Tests that need their own folders set these again; theirs win.
    """
    root = tmp_path_factory.mktemp("shortlist-home")
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(root / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(root / "data"))
