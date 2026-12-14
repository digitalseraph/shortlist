"""The Add a person form asks for titles, place and pay floor up front."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from shortlist import paths, profiles
from shortlist.config import load_prefs
from shortlist_web.app import create_app
from shortlist_web.routes.profiles import slugify


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("SHORTLIST_PROFILE", raising=False)
    return TestClient(create_app())


def _post(client: TestClient, **form: str) -> httpx.Response:
    data = {"display_name": "Claire", "titles": "French Teacher\nWorld Language Teacher"}
    return client.post("/profiles", data={**data, **form}, follow_redirects=False)


def test_form_asks_for_titles_place_and_pay(client: TestClient) -> None:
    page = client.get("/profiles/new").text
    for label in (
        '<label for="f-display_name">Name</label>',
        '<label for="f-titles">What jobs are you looking for?</label>',
        '<label for="f-place">Where?</label>',
        '<label for="f-comp_floor_usd">',
    ):
        assert label in page
    assert 'aria-describedby="h-titles"' in page
    assert 'list="place-options"' in page


def test_create_stores_their_own_search_and_lands_on_start(client: TestClient) -> None:
    r = _post(client, place="marietta, ga", comp_floor_usd="45,000", remote_ok="on")
    assert r.status_code == 303
    assert r.headers["location"] == "/p/claire/start"
    prefs = load_prefs(profiles.load("claire").prefs_path)
    assert prefs.titles == ["French Teacher", "World Language Teacher"]
    assert prefs.seniority == []
    assert prefs.locations == ["Marietta, GA"]
    assert prefs.search_locations == ["Marietta, GA"]
    assert prefs.comp_floor_usd == 45000
    assert prefs.remote_ok is True


def test_web_address_name_comes_from_the_name_when_left_empty(client: TestClient) -> None:
    r = _post(client, display_name="Zoë Martin")
    assert r.headers["location"] == "/p/zoe-martin/start"
    assert slugify("  Mary-Jo O'Neil ") == "mary-jo-o-neil"


def test_remote_as_the_place_switches_remote_on(client: TestClient) -> None:
    _post(client, place="Remote")
    prefs = load_prefs(profiles.load("claire").prefs_path)
    assert prefs.remote_ok is True and prefs.locations == []


def test_unknown_place_shows_inline_error_and_writes_nothing(client: TestClient) -> None:
    r = _post(client, place="Brunswik, GA")
    assert r.status_code == 400
    text = r.text
    assert "That place isn&#39;t one we know" in text or "That place isn't one we know" in text
    assert 'aria-invalid="true"' in text
    assert 'aria-describedby="h-place e-place"' in text
    assert 'value="Brunswik, GA"' in text
    assert profiles.list_profiles() == []
    assert not (paths.data_dir() / "profiles" / "claire").exists()


def test_titles_are_required(client: TestClient) -> None:
    r = _post(client, titles="  \n ")
    assert r.status_code == 400
    assert "Add at least one job title." in r.text
    assert profiles.list_profiles() == []


def test_pay_must_be_a_number(client: TestClient) -> None:
    r = _post(client, comp_floor_usd="lots")
    assert r.status_code == 400
    assert "Enter yearly pay in dollars" in r.text


def test_new_person_does_not_get_engineering_seed_values(client: TestClient) -> None:
    _post(client)
    raw = yaml.safe_load(profiles.load("claire").prefs_path.read_text())
    assert "Senior Backend Engineer" not in raw["titles"]
    assert raw["comp_floor_usd"] == 0
