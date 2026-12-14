"""State-changing requests from another site are refused (CSRF guard)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import profiles
from shortlist_web.app import create_app


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    profiles.create("david", "David")
    return TestClient(create_app())


def _purge(client: TestClient, **headers: str) -> int:
    return client.post("/p/david/jobs/purge-untailored", headers=headers).status_code


def test_post_without_origin_or_referer_is_allowed(client: TestClient) -> None:
    """CLI tools, curl and tests send neither header."""
    assert _purge(client) == 200


def test_post_from_the_same_origin_is_allowed(client: TestClient) -> None:
    assert _purge(client, origin="http://testserver") == 200


def test_post_from_another_origin_is_refused(client: TestClient) -> None:
    r = client.post("/p/david/jobs/purge-untailored", headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    assert "another site" in r.text


def test_opaque_null_origin_is_refused(client: TestClient) -> None:
    assert _purge(client, origin="null") == 403


def test_port_must_match_too(client: TestClient) -> None:
    assert _purge(client, origin="http://testserver:9999") == 403


def test_referer_is_checked_when_origin_is_absent(client: TestClient) -> None:
    assert _purge(client, referer="http://testserver/p/david/") == 200
    assert _purge(client, referer="https://evil.example/page") == 403


def test_get_from_another_origin_is_not_blocked(client: TestClient) -> None:
    r = client.get("/p/david/", headers={"origin": "https://evil.example"})
    assert r.status_code == 200


def test_profile_delete_from_another_site_is_refused(client: TestClient) -> None:
    r = client.post(
        "/profiles/david/delete",
        data={"confirm": "David"},
        headers={"origin": "https://evil.example"},
    )
    assert r.status_code == 403
    assert profiles.list_profiles()
