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


# --- Host allowlist (DNS rebinding) ------------------------------------------


def test_dns_rebinding_is_refused_even_when_origin_matches_host(client: TestClient) -> None:
    """evil.example re-pointed at 127.0.0.1: Host and Origin agree, but the host is unknown."""
    headers = {"host": "evil.example:8765", "origin": "http://evil.example:8765"}
    assert client.post("/p/david/jobs/purge-untailored", headers=headers).status_code == 400
    assert client.get("/p/david/", headers={"host": "evil.example:8765"}).status_code == 400


@pytest.mark.parametrize("host", ["localhost:8765", "127.0.0.1:8765", "[::1]:8765"])
def test_loopback_hosts_are_always_allowed(client: TestClient, host: str) -> None:
    assert _purge(client, host=host, origin=f"http://{host}") == 200


def test_loopback_origin_must_still_match_the_host(client: TestClient) -> None:
    assert _purge(client, host="localhost:8765", origin="http://127.0.0.1:3000") == 403


def test_a_lan_host_is_allowed_through_the_env_var(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `client` sets up a test David profile in temp folders.
    monkeypatch.setenv("SHORTLIST_ALLOWED_HOSTS", "testserver, nas.local ,192.168.1.20")
    lan = TestClient(create_app())
    for host in ("nas.local:8765", "192.168.1.20:8765"):
        assert _purge(lan, host=host, origin=f"http://{host}") == 200
    assert lan.get("/p/david/", headers={"host": "other.local:8765"}).status_code == 400


def test_without_the_env_var_only_loopback_is_trusted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `client` sets up a test David profile in temp folders.
    monkeypatch.delenv("SHORTLIST_ALLOWED_HOSTS")
    strict = TestClient(create_app())
    assert strict.get("/p/david/").status_code == 400  # Host: testserver
    assert strict.get("/p/david/", headers={"host": "localhost:8765"}).status_code == 200


def test_web_command_trusts_the_host_it_binds_to(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `client` sets up a test David profile in temp folders.
    monkeypatch.delenv("SHORTLIST_ALLOWED_HOSTS")
    app = create_app(extra_hosts=["nas.local"])
    r = TestClient(app).get("/p/david/", headers={"host": "nas.local:8765"})
    assert r.status_code == 200


# --- Sec-Fetch-Site ----------------------------------------------------------


def test_sec_fetch_site_same_origin_or_none_is_allowed(client: TestClient) -> None:
    assert _purge(client, **{"sec-fetch-site": "same-origin"}) == 200
    assert _purge(client, **{"sec-fetch-site": "none"}) == 200


def test_sec_fetch_site_cross_site_wins_over_a_matching_origin(client: TestClient) -> None:
    assert _purge(client, **{"sec-fetch-site": "cross-site"}) == 403
    assert _purge(client, origin="http://testserver", **{"sec-fetch-site": "cross-site"}) == 403
