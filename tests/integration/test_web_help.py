"""The help page and its sidebar link."""

from __future__ import annotations

import re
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
    profiles.create("sam", "Sam")
    return TestClient(create_app())


def test_help_page_covers_every_page(client: TestClient) -> None:
    r = client.get("/p/sam/help")
    assert r.status_code == 200
    for heading in ("Jobs", "Applications", "Resume", "Sources", "Preferences", "Costs", "Logs"):
        assert f">{heading}</h2>" in r.text


def test_contents_links_point_at_sections(client: TestClient) -> None:
    text = client.get("/p/sam/help").text
    targets = re.findall(r'<a href="#([a-z]+)">', text)
    assert targets, "the contents list is empty"
    for target in targets:
        assert f'id="{target}"' in text


def test_sidebar_links_to_help_and_marks_it_current(client: TestClient) -> None:
    assert 'href="/p/sam/help"' in client.get("/p/sam/").text
    page = client.get("/p/sam/help").text
    assert re.search(r'href="/p/sam/help" aria-current="page"', page)


def test_help_names_the_buttons_people_press(client: TestClient) -> None:
    # The page tells people what to press, so the names must match the real buttons.
    help_text = client.get("/p/sam/help").text
    jobs_page = client.get("/p/sam/").text
    for button in ("Find new jobs", "Score jobs"):
        assert button in jobs_page
        assert button in help_text
