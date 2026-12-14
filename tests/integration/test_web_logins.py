"""Per-person logins: signing in, staying in your own profile, and the Logins page."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortlist import accounts, profiles, state
from shortlist_web import auth
from shortlist_web.app import create_app

PASSWORD = "correct horse battery"


@pytest.fixture
def app_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    # Wrong-password counts live in memory; start each test with none.
    monkeypatch.setattr(auth, "_failures", defaultdict(deque))
    profiles.create("david", "David")
    profiles.create("katherine", "Katherine")
    # As if from a browser on this computer; first-login setup needs that.
    return TestClient(create_app(), client=("127.0.0.1", 50000))


@pytest.fixture
def with_logins(app_client: TestClient) -> TestClient:
    accounts.add("david", PASSWORD, admin=True, profile=None)
    accounts.add("kat", PASSWORD, admin=False, profile="katherine")
    return app_client


def _sign_in(client: TestClient, username: str, password: str = PASSWORD) -> int:
    r = client.post(
        "/login", data={"username": username, "password": password}, follow_redirects=False
    )
    return r.status_code


def test_without_logins_everything_stays_open(app_client: TestClient) -> None:
    assert app_client.get("/p/katherine/").status_code == 200
    assert app_client.get("/login", follow_redirects=False).status_code == 303


def test_signed_out_visitor_is_sent_to_sign_in(with_logins: TestClient) -> None:
    r = with_logins.get("/p/katherine/resume?x=1", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=/p/katherine/resume%3Fx%3D1"


def test_htmx_request_gets_a_client_side_redirect(with_logins: TestClient) -> None:
    r = with_logins.get("/p/katherine/", headers={"HX-Request": "true"}, follow_redirects=False)
    assert r.status_code == 401
    assert r.headers["HX-Redirect"].startswith("/login")


def test_static_files_and_sign_in_page_stay_open(with_logins: TestClient) -> None:
    assert with_logins.get("/login").status_code == 200
    assert with_logins.get("/static/style.css").status_code == 200


def test_wrong_password_is_refused(with_logins: TestClient) -> None:
    assert _sign_in(with_logins, "kat", "not the password") == 401
    assert with_logins.get("/p/katherine/", follow_redirects=False).status_code == 303


def test_repeated_wrong_passwords_pause_sign_in(with_logins: TestClient) -> None:
    for _ in range(auth.MAX_FAILURES):
        _sign_in(with_logins, "kat", "not the password")
    assert _sign_in(with_logins, "kat") == 429


def test_sign_in_returns_to_a_local_page_only(with_logins: TestClient) -> None:
    r = with_logins.post(
        "/login",
        data={"username": "kat", "password": PASSWORD, "next": "//evil.example/x"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/"


def test_person_sees_only_their_own_profile(with_logins: TestClient) -> None:
    assert _sign_in(with_logins, "kat") == 303
    assert with_logins.get("/p/katherine/").status_code == 200
    page = with_logins.get("/p/katherine/settings").text
    assert "/p/david/" not in page  # not in the person switcher
    assert "Shared settings" not in page
    assert 'href="/logins"' not in page
    assert with_logins.get("/p/david/").status_code == 404
    assert with_logins.get("/profiles").status_code == 404
    assert with_logins.get("/logins").status_code == 404


def test_person_cannot_change_shared_settings(with_logins: TestClient) -> None:
    _sign_in(with_logins, "kat")
    r = with_logins.post("/p/katherine/settings/config", data={"text": "x: 1"})
    assert r.status_code == 404


def test_bare_paths_send_a_person_to_their_own_profile(with_logins: TestClient) -> None:
    _sign_in(with_logins, "kat")
    r = with_logins.get("/applications", follow_redirects=False)
    assert r.headers["location"] == "/p/katherine/applications"


def test_admin_sees_everyone(with_logins: TestClient) -> None:
    _sign_in(with_logins, "david")
    assert with_logins.get("/p/katherine/").status_code == 200
    assert with_logins.get("/p/david/").status_code == 200
    assert "kat" in with_logins.get("/logins").text


def test_sign_out_ends_the_session(with_logins: TestClient) -> None:
    _sign_in(with_logins, "kat")
    with_logins.post("/logout")
    assert with_logins.get("/p/katherine/", follow_redirects=False).status_code == 303


def test_new_password_signs_out_other_browsers(with_logins: TestClient) -> None:
    _sign_in(with_logins, "kat")
    accounts.set_password("kat", "another long password")
    assert with_logins.get("/p/katherine/", follow_redirects=False).status_code == 303


def test_forged_or_expired_cookies_are_refused(with_logins: TestClient) -> None:
    kat = accounts.find("kat")
    assert kat is not None
    token = auth.session_token(kat)
    payload, _sig = token.rsplit(".", 1)
    assert auth.account_for(token) == kat
    assert auth.account_for(f"{payload}.{'0' * 64}") is None
    assert auth.account_for(token, now=time.time() + auth.SESSION_SECONDS + 1) is None


def test_first_login_is_an_admin_and_is_signed_in(app_client: TestClient) -> None:
    r = app_client.post(
        "/logins",
        data={"username": "david", "password": PASSWORD, "role": "person"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    created = accounts.find("david")
    assert created is not None and created.admin
    assert app_client.get("/p/katherine/").status_code == 200  # signed in by the cookie


def test_admin_adds_a_person_login(with_logins: TestClient) -> None:
    _sign_in(with_logins, "david")
    r = with_logins.post(
        "/logins",
        data={"username": "sam", "password": PASSWORD, "role": "person", "profile": "david"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    sam = accounts.find("sam")
    assert sam is not None and sam.profile == "david" and not sam.admin


def test_person_login_needs_a_real_profile(with_logins: TestClient) -> None:
    _sign_in(with_logins, "david")
    r = with_logins.post(
        "/logins",
        data={"username": "sam", "password": PASSWORD, "role": "person", "profile": "ghost"},
    )
    assert r.status_code == 400
    assert accounts.find("sam") is None


def test_saved_note_cannot_be_set_from_a_link(with_logins: TestClient) -> None:
    _sign_in(with_logins, "david")
    page = with_logins.get("/logins?saved=Call+this+number").text
    assert "Call this number" not in page


def test_first_login_must_be_made_on_this_computer(app_client: TestClient) -> None:
    # app_client points the config and data dirs at a temp folder.
    remote = TestClient(create_app(), client=("192.168.1.20", 50000))
    r = remote.post("/logins", data={"username": "eve", "password": PASSWORD})
    assert r.status_code == 403
    assert not accounts.logins_required()


def test_wrong_passwords_elsewhere_do_not_lock_out_this_address(with_logins: TestClient) -> None:
    attacker = TestClient(create_app(), client=("192.168.1.20", 50000))
    for _ in range(auth.MAX_FAILURES):
        attacker.post("/login", data={"username": "david", "password": "guess guess guess"})
    assert _sign_in(with_logins, "david") == 303


def test_a_garbled_cookie_is_refused_not_an_error(with_logins: TestClient) -> None:
    assert auth.account_for("abc.\u00e9t\u00e9") is None


def test_a_removed_and_re_added_login_does_not_revive_old_cookies(
    with_logins: TestClient,
) -> None:
    _sign_in(with_logins, "kat")
    accounts.remove("kat")
    accounts.add("kat", PASSWORD, admin=False, profile="katherine")
    assert with_logins.get("/p/katherine/", follow_redirects=False).status_code == 303


def test_a_person_visiting_does_not_move_the_admins_last_profile(
    with_logins: TestClient,
) -> None:
    state.set_last_profile("david")
    _sign_in(with_logins, "kat")
    with_logins.get("/p/katherine/")
    assert state.get_last_profile() == "david"


def test_a_full_failure_table_keeps_recent_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "_failures", defaultdict(deque))
    monkeypatch.setattr(auth, "_MAX_TRACKED", 4)
    now = time.time()
    for _ in range(auth.MAX_FAILURES):
        auth.record_failure("10.0.0.1", "david", now=now)
    # Old failures from elsewhere fill the table past its limit.
    for i in range(5):
        auth.record_failure(f"10.0.1.{i}", "x", now=now - auth.FAILURE_WINDOW_S - 1)
    auth.record_failure("10.0.2.1", "y", now=now)
    assert auth.throttled("10.0.0.1", "david", now=now)
