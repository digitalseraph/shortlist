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
from shortlist.sources._ratelimit import clock
from shortlist.store import db as store_db
from shortlist.store import pauses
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


def _legend(page: str, label: str) -> str:
    start = page.index(f'<span class="source-name">{label}</span>')
    return page[start : page.index("</legend>", start)]


def test_switched_on_source_with_an_empty_list_needs_setup(client: TestClient) -> None:
    client.post(
        "/p/sam/sources",
        data=_form(lever_companies="acme", **{"on.lever": "on", "on.ashby": "on"}),
    )
    page = client.get("/p/sam/sources").text
    assert ">On</span>" in _legend(page, "Lever")
    assert ">Needs setup</span>" in _legend(page, "Ashby")
    assert "Add companies so it has something to search." in page
    assert ">Off</span>" in _legend(page, "Greenhouse")


def test_source_missing_its_key_needs_setup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    client.post("/p/sam/sources", data=_form(jooble_queries="pacs", **{"on.jooble": "on"}))
    page = client.get("/p/sam/sources").text
    assert ">Needs setup</span>" in _legend(page, "Jooble")
    assert "Needs a key that isn&#39;t set yet." in page


def test_sources_are_grouped_by_how_they_are_reached(client: TestClient) -> None:
    page = client.get("/p/sam/sources").text
    headings = ["Employer career sites", "Job search sites", "Job feeds", "Public listings"]
    positions = [page.index(f">{h}</h2>") for h in headings]
    assert positions == sorted(positions)
    assert 'class="save-bar"' in page
    assert 'aria-describedby="h-lever_companies"' in page


def test_source_settings_are_folded_with_an_entry_count(client: TestClient) -> None:
    client.post("/p/sam/sources", data=_form(lever_companies="acme\nbeta", **{"on.lever": "on"}))
    page = client.get("/p/sam/sources").text
    assert '<details class="source-settings">' in page
    assert '<details class="source-settings" open' not in page
    assert "Settings (2 entries)" in page
    # Folded fields still post their values.
    assert "acme\nbeta" in page


def _source_card(page: str, label: str) -> str:
    start = page.index(f'<span class="source-name">{label}</span>')
    return page[start : page.index("</fieldset>", start)]


def test_card_lists_paused_targets_with_a_try_now_button(client: TestClient) -> None:
    prof = profiles.load("sam")
    p = pauses.pause(prof.db_path, "workday", "philips.wd3.myworkdayjobs.com/x", label="Philips")
    card = _source_card(client.get("/p/sam/sources").text, "Workday career sites")
    assert "Philips" in card
    assert f"Paused until {clock(p.until)}" in card
    assert 'value="workday|philips.wd3.myworkdayjobs.com/x"' in card
    assert "Try now" in card


def test_try_now_clears_that_pause(client: TestClient) -> None:
    prof = profiles.load("sam")
    pauses.pause(prof.db_path, "workday", "philips.wd3.myworkdayjobs.com/x", label="Philips")
    pauses.pause(prof.db_path, "jooble", "", until=datetime.now(UTC) + timedelta(hours=3))

    r = client.post(
        "/p/sam/sources/resume", data={"pause": "workday|philips.wd3.myworkdayjobs.com/x"}
    )

    assert r.status_code == 200
    assert "Philips will be tried on the next search." in r.text
    assert pauses.active_pauses(prof.db_path, "workday") == {}
    assert set(pauses.active_pauses(prof.db_path, "jooble")) == {""}  # others stay paused
    assert "Paused until" in _source_card(r.text, "Jooble")


def test_try_now_with_a_bad_value_changes_nothing(client: TestClient) -> None:
    r = client.post("/p/sam/sources/resume", data={"pause": "nonsense"})
    assert r.status_code == 400
