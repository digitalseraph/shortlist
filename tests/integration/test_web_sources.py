"""The Sources page: every source described, switched on or off per person."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

from shortlist import profiles
from shortlist.config import load_prefs
from shortlist.sources import catalog
from shortlist.store import db as store_db
from shortlist_web.app import create_app


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    profiles.create("sam", "Sam")
    return TestClient(create_app())


def _form(**extra: str) -> dict[str, str]:
    """A Sources form with every list empty and every switch off, plus `extra`."""
    data = {s.name: "" for info in catalog.built() for s in info.fields}
    return data | extra


def test_page_lists_every_source_with_what_it_targets(client: TestClient) -> None:
    page = client.get("/p/sam/sources").text
    for info in catalog.CATALOG:
        assert str(escape(info.label)) in page, info.key
    assert "Hospital systems and health-IT vendors" in page  # Workday's targets
    assert "USAJOBS_API_KEY" in page  # what a source needs is shown


def test_switching_a_source_off_keeps_its_settings(client: TestClient) -> None:
    r = client.post(
        "/p/sam/sources",
        data=_form(lever_companies="acme\nbeta", ashby_companies="gamma", **{"on.ashby": "on"}),
    )
    assert r.status_code == 200
    prefs = load_prefs(profiles.load("sam").prefs_path)
    assert prefs.lever_companies == ["acme", "beta"]
    assert "lever" in prefs.disabled_sources
    assert "ashby" not in prefs.disabled_sources
    assert catalog.is_enabled(prefs, catalog.get("ashby"))


def test_flag_sources_follow_their_switch(client: TestClient) -> None:
    client.post("/p/sam/sources", data=_form(**{"on.remotive": "on"}))
    prefs = load_prefs(profiles.load("sam").prefs_path)
    assert prefs.remotive_enabled is True
    assert prefs.hn_enabled is False


def test_saving_sources_keeps_search_preferences(client: TestClient) -> None:
    path = profiles.load("sam").prefs_path
    titles_before = load_prefs(path).titles
    client.post("/p/sam/sources", data=_form(**{"on.remotive": "on"}))
    assert load_prefs(path).titles == titles_before


def test_page_shows_each_sources_status(client: TestClient) -> None:
    prof = profiles.load("sam")
    store_db.mark_source_cooldown(
        prof.db_path, "indeed", until=datetime.now(UTC) + timedelta(hours=5)
    )
    page = client.get("/p/sam/sources").text
    assert "Paused until" in page


def test_nav_links_to_sources(client: TestClient) -> None:
    assert 'href="/p/sam/sources"' in client.get("/p/sam/logs").text


def test_settings_page_no_longer_has_source_fields(client: TestClient) -> None:
    page = client.get("/p/sam/settings").text
    assert 'name="lever_companies"' not in page
    assert 'href="/p/sam/sources"' in page
